import rule from "../../src/rules/no-erased-zod-literal-union.js";
import { FIXTURES, ruleTester, typed } from "./_tester.js";

const TESTER = ruleTester({ cwd: FIXTURES });

const LOCALE = 'import { z } from "zod"; type Locale = "en" | "fr" | "de"; const LocaleSchema = z.enum(["en", "fr", "de"]);';
const CLIENT = LOCALE + "declare const client: { getRule(): Promise<{ id: string; locale?: Locale; module: string }> };";
const ERASED_EXAMPLE = CLIENT + "const RuleSchema = z.object({ id: z.string(), locale: z.string(), module: z.string() }); export async function load() { return RuleSchema.parse(await client.getRule()); }";
const KEPT_EXAMPLE = CLIENT + "const RuleSchema = z.object({ id: z.string(), locale: LocaleSchema, module: z.string() }); export async function load() { return RuleSchema.parse(await client.getRule()); }";
const RESULT = LOCALE + 'declare const row: { result: { status: "ok"; locale: string } | { status: "failed"; locale: Locale } | null };';
const REPLACED = LOCALE + 'declare const row: { locale: Locale; tags: string[] | null };';
const REPLACE_TAGS = '.transform((data): Omit<typeof data, "tags"> & { tags: string[] } => ({ ...data, tags: data.tags ?? [] })); Schema.parse(row);';
const TREE = LOCALE + "interface Tree { locale: Locale; left: Tree | null; right: Tree | null } declare const row: Tree;";
const CYCLE = LOCALE + "interface Item { locale: Locale; link: Link } interface Link { item: Item } declare const row: Item;";
const GRAPH = LOCALE + "interface Row { locale: Locale; b: B | null; c: C | null } interface B extends Row { isB: true } interface C extends Row { isC: true } declare const row: Row;";
const GRAPH_FIELDS = "locale: z.string(), get b() { return B.nullable(); }, get c() { return C.nullable(); }";
const VARIANTS = LOCALE + 'declare const row: { type: "a"; locale: Locale; n: number } | { type: "b"; text: string; n: number };';
const nested = (levels: number, schema: string) => {
  const wrap = (open: string, inner: string, close: string) => open.repeat(levels - 1) + inner + close.repeat(levels - 1);
  return LOCALE + `const Schema = ${wrap("z.object({ a: ", `z.object({ locale: ${schema} })`, " })")}; declare const row: ${wrap("{ a: ", "{ locale: Locale }", " }")}; Schema.parse(row);`;
};
const error = (path: string) => ({ messageId: "erased", data: { path, domain: '"de" | "en" | "fr"' } }) as const;

TESTER.run("no-erased-zod-literal-union", rule, typed({
  valid: [
    { name: "schema keeps the domain", code: KEPT_EXAMPLE },
    { name: "unknown boundary input", code: LOCALE + "const Schema = z.object({ locale: z.string() }); export function read(raw: unknown) { return Schema.parse(raw); }" },
    { name: "open string source", code: LOCALE + "const Schema = z.object({ locale: z.string() }); declare const row: { locale: string }; Schema.parse(row);" },
    { name: "single literal tag", code: LOCALE + 'const Schema = z.object({ kind: z.string() }); declare const row: { kind: "rule" }; Schema.parse(row);' },
    { name: "literal mixed with open string", code: LOCALE + 'const Schema = z.object({ locale: z.string() }); declare const row: { locale: Locale | (string & {}) }; Schema.parse(row);' },
    { name: "number literal domain", code: 'import { z } from "zod"; const Schema = z.object({ level: z.number() }); declare const row: { level: 1 | 2 }; Schema.parse(row);' },
    { name: "string field holds a number domain", code: 'import { z } from "zod"; const Schema = z.object({ level: z.string() }); declare const row: { level: 1 | 2 }; Schema.safeParse(row);' },
    { name: "free-text field beside a domain", code: CLIENT + "const Schema = z.object({ id: z.string(), module: z.string() }); export async function load() { return Schema.parse(await client.getRule()); }" },
    { name: "root primitive parse is a boundary check", code: LOCALE + "declare const locale: Locale; z.string().parse(locale);" },
    { name: "tests may parse fixtures loosely", filename: "rule.test.ts", code: ERASED_EXAMPLE },
    { name: "generated code is owned by its generator", code: "// @generated\n" + ERASED_EXAMPLE },
    { name: "open domain keeps known literals beside a branded string", code: CLIENT + 'const Open = z.union([LocaleSchema, z.string().brand<"UnknownLocale">()]); const Schema = z.object({ id: z.string(), locale: Open.optional(), module: z.string() }); export async function load() { return Schema.parse(await client.getRule()); }' },
    { name: "open domain in arrays and nullable fields", code: LOCALE + 'const Open = z.union([LocaleSchema, z.string().brand<"UnknownLocale">()]); const Schema = z.object({ locales: z.array(Open), primary: Open.nullish() }); declare const row: { locales: Locale[]; primary?: Locale | null }; Schema.parse(row);' },
    { name: "unknown value replaced by a fallback", code: LOCALE + 'const Schema = z.object({ locale: LocaleSchema.nullable().catch(null) }); declare const row: { locale: Locale | null }; Schema.parse(row);' },
    { name: "tagged variant keeps its domain", code: RESULT + 'const Schema = z.object({ result: z.discriminatedUnion("status", [z.object({ status: z.literal("ok"), locale: z.string() }), z.object({ status: z.literal("failed"), locale: LocaleSchema })]).nullable() }); Schema.parse(row);' },
    { name: "one decoded object for variants with an open field", code: RESULT + 'const Schema = z.object({ result: z.object({ status: z.enum(["ok", "failed"]), locale: z.string() }).nullable() }); Schema.parse(row);' },
    { name: "untagged variants are ambiguous", code: LOCALE + "const Schema = z.object({ result: z.union([z.object({ locale: z.string(), a: z.string() }), z.object({ locale: z.string(), b: z.string() })]) }); declare const row: { result: { locale: Locale; a: string } | { locale: Locale; b: string } }; Schema.parse(row);" },
    { name: "non-zod parse API", code: LOCALE + 'const Parser = { parse(row: { locale: Locale }) { return { locale: String(row.locale) }; } }; declare const row: { locale: Locale }; Parser.parse(row);' },
    { name: "transform that replaces one field keeps the domain", code: REPLACED + "const Schema = z.object({ locale: LocaleSchema, tags: z.array(z.string()).nullable() })" + REPLACE_TAGS },
    { name: "branded string field", code: LOCALE + 'const Schema = z.object({ locale: z.string().brand<"Locale">() }); declare const row: { locale: Locale }; Schema.parse(row);' },
    { name: "decoded intersection of an object with a primitive", code: LOCALE + "const Schema = z.object({ value: z.custom<string & { locale: string }>() }); declare const row: { value: { locale: Locale } }; Schema.parse(row);" },
    { name: "argument intersects an object with a primitive", code: LOCALE + "const Schema = z.object({ locale: z.string() }); declare const row: string & { locale: Locale }; Schema.parse(row);" },
    { name: "intersection narrows the string back to the domain", code: LOCALE + "const Schema = z.object({ locale: z.string() }).and(z.object({ locale: LocaleSchema })); declare const row: { locale: Locale }; Schema.parse(row);" },
    { name: "union of intersections keeps the domain", code: VARIANTS + 'const Schema = z.union([z.object({ type: z.literal("a"), locale: LocaleSchema }).and(z.object({ n: z.number() })), z.object({ type: z.literal("b"), text: z.string() }).and(z.object({ n: z.number() }))]); Schema.parse(row);' },
    { name: "recursive type keeps the domain", code: TREE + "const Schema = z.object({ locale: LocaleSchema, get left() { return Schema.nullable(); }, get right() { return Schema.nullable(); } }); Schema.parse(row);" },
    { name: "six levels keep the domain", code: nested(6, "LocaleSchema") },
    { name: "seven levels are past the limit", code: nested(7, "z.string()") },
  ],
  invalid: [
    { name: "decoder erases a generated domain", code: ERASED_EXAMPLE, output: null, errors: [error("locale")] },
    { name: "nullable and optional wrappers", code: LOCALE + "const Schema = z.object({ locale: z.string().nullish() }); declare const row: { locale?: Locale | null }; Schema.safeParse(row);", output: null, errors: [error("locale")] },
    { name: "array elements", code: LOCALE + "const Schema = z.object({ locales: z.array(z.string()) }); declare const row: { locales: Locale[] }; Schema.parse(row);", output: null, errors: [error("locales[]")] },
    { name: "array of records", code: LOCALE + "const Schema = z.array(z.object({ locale: z.string() })); declare const rows: { locale: Locale }[]; Schema.parse(rows);", output: null, errors: [error("[].locale")] },
    { name: "nested record", code: LOCALE + "const Schema = z.object({ settings: z.object({ locale: z.string() }) }); declare const row: { settings: { locale: Locale } }; Schema.parse(row);", output: null, errors: [error("settings.locale")] },
    { name: "tagged union variant", code: RESULT + 'const Schema = z.object({ result: z.discriminatedUnion("status", [z.object({ status: z.literal("ok"), locale: z.string() }), z.object({ status: z.literal("failed"), locale: z.string() })]).nullable() }); Schema.parse(row);', output: null, errors: [error("result.locale")] },
    { name: "tagged union in an array", code: LOCALE + 'const Schema = z.array(z.union([z.object({ type: z.literal("a"), locale: z.string() }), z.object({ type: z.literal("b"), text: z.string() })])); declare const rows: ({ type: "a"; locale: Locale } | { type: "b"; text: string })[]; Schema.parse(rows);', output: null, errors: [error("[].locale")] },
    { name: "loose object with catchall", code: LOCALE + "const Schema = z.object({ locale: z.string() }).catchall(z.unknown()); declare const row: { locale: Locale }; Schema.parse(row);", output: null, errors: [error("locale")] },
    { name: "union with a plain string still decodes to string", code: LOCALE + "const Schema = z.object({ locale: z.union([LocaleSchema, z.string()]) }); declare const row: { locale: Locale }; Schema.parse(row);", output: null, errors: [error("locale")] },
    { name: "one report per schema field in a file", code: CLIENT + "const RuleSchema = z.object({ locale: z.string() }); export async function a() { return RuleSchema.parse(await client.getRule()); } export async function b() { return RuleSchema.parse(await client.getRule()); }", output: null, errors: [error("locale")] },
    { name: "spa alias erasing literal union", code: LOCALE + "const Schema = z.object({ locale: z.string() }); declare const row: { locale: Locale }; async function f() { return Schema.spa(row); }", output: null, errors: [error("locale")] },
    { name: "standalone zod v4 parse erasing literal union", code: 'import { object, parse, string } from "zod/v4"; type Locale = "en" | "fr" | "de"; const Schema = object({ locale: string() }); declare const row: { locale: Locale }; parse(Schema, row);', output: null, errors: [error("locale")] },
    { name: "transform that replaces one field", code: REPLACED + "const Schema = z.object({ locale: z.string(), tags: z.array(z.string()).nullable() })" + REPLACE_TAGS, output: null, errors: [error("locale")] },
    { name: "argument is an intersection of objects", code: LOCALE + "const Schema = z.object({ locale: z.string() }); declare const row: { id: string } & { locale: Locale }; Schema.parse(row);", output: null, errors: [error("locale")] },
    { name: "union of intersections", code: VARIANTS + 'const Schema = z.union([z.object({ type: z.literal("a"), locale: z.string() }).and(z.object({ n: z.number() })), z.object({ type: z.literal("b"), text: z.string() }).and(z.object({ n: z.number() }))]); z.object({ value: Schema }).parse({ value: row });', output: null, errors: [error("value.locale")] },
    { name: "five levels", code: nested(5, "z.string()"), output: null, errors: [error("a.a.a.a.locale")] },
    { name: "six levels", code: nested(6, "z.string()"), output: null, errors: [error("a.a.a.a.a.locale")] },
    { name: "recursive type is not compared inside itself", code: TREE + "const Schema = z.object({ locale: z.string(), get left() { return Schema.nullable(); }, get right() { return Schema.nullable(); } }); Schema.parse(row);", output: null, errors: [error("locale"), error("left.locale"), error("right.locale")] },
    { name: "mutually recursive types are not compared inside themselves", code: CYCLE + "const Link = z.object({ get item() { return Schema; } }); const Schema = z.object({ locale: z.string(), get link() { return Link; } }); Schema.parse(row);", output: null, errors: [error("locale")] },
    { name: "a type known to be recursive is not compared again on another path", code: GRAPH + `const B = z.object({ isB: z.literal(true), ${GRAPH_FIELDS} }); const C = z.object({ isC: z.literal(true), ${GRAPH_FIELDS} }); const Schema = z.object({ ${GRAPH_FIELDS} }); Schema.parse(row);`, output: null, errors: [error("locale"), error("b.locale"), error("b.c.locale"), error("c.locale")] },
    { name: "a shared type is compared on every path when it is not recursive", code: LOCALE + "const Schema = z.object({ locales: z.array(z.string()), inner: z.object({ locales: z.array(z.string()) }) }); declare const row: { locales: Locale[]; inner: { locales: Locale[] } }; Schema.parse(row);", output: null, errors: [error("locales[]"), error("inner.locales[]")] },
  ],
}));
