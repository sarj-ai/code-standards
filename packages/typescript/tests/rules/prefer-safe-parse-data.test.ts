// vitest: shared-module-graph
import { PREFER_SAFE_PARSE_DATA_DOCUMENTATION as DOCS } from "../../src/docs/prefer-safe-parse-data.js";
import rule from "../../src/rules/prefer-safe-parse-data.js";
import { ruleTester } from "./_tester.js";

const [checksSuccess, readsData, returnsFallback, nullableData] = DOCS.examples;

const read = (schema: string, choice: string, declaration = "const p = S.safeParse(v);"): string =>
  `import { z } from "zod"; const S = ${schema}; export function read(v: unknown) { ${declaration} ${choice} }`;
const inlined = (schema: string, choice: string): string =>
  `import { z } from "zod"; const S = ${schema}; export function read(v: unknown) { ${choice} }`;
const ternary = (schema: string, fallback: string): string => read(schema, `return p.success ? p.data : ${fallback};`);
const imported = (choice: string, path = "./schemas"): string => `import { OrderSchema } from "${path}"; export function read(v: unknown) { ${choice} }`;

const silent = (schema: string, fallback: string) => ({ name: `${schema} may give what ${fallback} replaces`, code: ternary(schema, fallback) });
const fixed = (schema: string, fallback: string) => ({
  name: `${schema} never gives what ${fallback} replaces`,
  code: ternary(schema, fallback),
  errors: [{ messageId: "useFallback" }],
  output: inlined(schema, `return S.safeParse(v).data ?? ${fallback};`),
});
const readsUndefined = (code: string, output: string | null) => ({ code, errors: [{ messageId: "readData" }], output });

ruleTester().run("prefer-safe-parse-data", rule, {
  valid: [
    readsData.files[0].source,
    nullableData.files[0].source,
    silent("z.unknown()", "null"),
    silent("z.any()", "null"),
    silent("z.custom<string>()", "null"),
    silent("z.string().optional()", "null"),
    silent("z.string().exactOptional()", "null"),
    silent("z.string().nullish()", "null"),
    silent("z.optional(z.string())", "null"),
    silent("z.string().transform((text) => lookup(text))", "null"),
    silent("z.preprocess(trim, z.string())", "null"),
    silent("z.string().transform((text) => { return []; })", "null"),
    silent("z.string().transform(toRow)", "null"),
    ...["and(other)", "apply(wrap)", "catch(fallback)", "clone(def)", "default(fallback)", "or(other)", "overwrite(trim)", "prefault(fallback)", "removeDefault()", "innerType()", "sourceType()", "unwrap()"]
      .map((method) => silent(`z.string().${method}`, "null")),
    silent("z.union([z.string(), z.undefined()])", "null"),
    silent("z.union([z.string(), ...others])", "null"),
    silent("z.union(options)", "null"),
    silent("z.discriminatedUnion('kind', [A, B])", "null"),
    silent("z.literal([undefined, value])", "null"),
    silent("z.literal(['a', void 0])", "null"),
    silent("z.xor([z.string(), z.undefined()])", "null"),
    silent("z.string().pipe(z.unknown())", "null"),
    silent("z.object({ id: z.string() }).shape.id", "null"),
    silent("z.string().nullable()", "''"),
    silent("z.nullable(z.string())", "''"),
    silent("z.null()", "''"),
    silent("z.json()", "''"),
    silent("z.literal([null, 'a'])", "''"),
    silent("z.union([z.string(), z.null()])", "''"),
    silent("z.lazy(() => S)", "null"),
    "import { z } from 'zod'; const S = Later; const Later = S; export function read(v) { const p = S.safeParse(v); return p.success ? p.data : null; }",
    "import { z } from 'zod'; let S = z.string(); S = z.any(); export function read(v) { const p = S.safeParse(v); return p.success ? p.data : null; }",
    read("z.string()", "return p.success ? p.data : p.error;"),
    read("z.string()", "if (!p.success) report(p.error); return p.success ? p.data : undefined;"),
    read("z.string()", "return p.success ? p.data.length : undefined;"),
    read("z.string()", "return p.success ? q.data : undefined;"),
    read("z.string()", "return p.success ? undefined : p.data;"),
    read("z.string()", "return p.success ? p.value : undefined;"),
    read("z.string()", "return p.success ? p?.data : undefined;"),
    read("z.string()", "if (p.success) { log(p); return p.data; } return undefined;"),
    read("z.string()", "if (!p.success) { return undefined; log(); } return p.data;"),
    read("z.string()", "return p.error ? undefined : p.data;"),
    read("z.string()", "if (!p.success) throw new Error('invalid'); return p.data;"),
    read("z.string()", "if (!p.success) { report(); return undefined; } return p.data;"),
    read("z.string()", "if (p.success) return p.data; report(); return undefined;"),
    read("z.string()", "if (p.success) return p.data;"),
    read("z.string()", "if (p.success) return p.data; return load(v);"),
    read("z.string()", "return p.success ? p.data : undefined;", "let p = S.safeParse(v); p = S.safeParse(1);"),
    read("z.string()", "return p.success ? p.data : undefined;", "const p = S.safeParseAsync(v);"),
    read("z.string()", "return p.success ? p.data : undefined;", "const p = S.parse(v);"),
    read("z.string()", "return p.success ? p.data : undefined;", "const p = S?.safeParse(v);"),
    read("z.string()", "return p.success ? p.data : undefined;", "const p = S.safeParse?.(v);"),
    read("z.string()", "return p.success ? p.data : undefined;", "const p = await S.parseAsync(v);").replace("export", "export async"),
    ternary("z.unknown()", "missing"),
    ternary("z.unknown()", "!0"),
    ternary("z.unknown()", "void report()"),
    "import { z } from 'zod'; const S = z.string(); export const p = S.safeParse(v); export const text = p.success ? p.data : undefined;",
    "export function read(schema, v) { const p = schema.safeParse(v); return p.success ? p.data : null; }",
    "import * as v from 'valibot'; import { Order } from './schemas'; export function read(x) { const p = v.safeParse(Order, x); return p.success ? p.data : undefined; }",
    "const OrderSchema = { safeParse: (v) => ({ success: false, data: v }) }; export function read(v) { const p = OrderSchema.safeParse(v); return p.success ? p.data : undefined; }",
    "const OrderSchema = new OrderParser(); export function read(v) { const p = OrderSchema.safeParse(v); return p.success ? p.data : undefined; }",
    "interface Parser<T> { safeParse(v: unknown): Result<T> } export function read<T>(schema: Parser<T>, v: unknown) { const p = schema.safeParse(v); return p.success ? p.data : undefined; }",
    "import type { Schema } from './parser'; export function read<S extends Schema>(schema: S, v: unknown) { const p = schema.safeParse(v); return p.success ? p.data : undefined; }",
    ...["schema, v", "{ schema }: { schema: Parser }, v"].map((parameters) =>
      `export function read(${parameters}) { const p = schema.safeParse(v); return p.success ? p.data : undefined; }`),
    "export function read(options, v) { const p = options.schema.safeParse(v); return p.success ? p.data : undefined; }",
    "const nameSchema = parserFor('name'); export function read(v) { const p = nameSchema.safeParse(v); return p.success ? p.data : undefined; }",
    "export function read(zoneParser, v) { const p = zoneParser.safeParse(v); return p.success ? p.data : undefined; }",
    "import { parser } from './parser'; export function read(v) { const p = parser.safeParse(v); return p.success ? p.data : undefined; }",
    "import { z } from 'zod'; const { itemSchema } = z.object(shape); export function read(v) { const p = itemSchema.safeParse(v); return p.success ? p.data : null; }",
    "import type { z } from 'zod'; export function read<T>(schema: z.ZodType<T>, v: unknown, fallback: T) { const p = schema.safeParse(v); return p.success ? p.data : fallback; }",
    "export function read(v) { const p = parser.safeParse(v); return p.success ? p.data : undefined; }",
    imported("const p = OrderSchema.nullable().safeParse(v); return p.success ? p.data : '';"),
    imported("const p = OrderSchema.shape.id.safeParse(v); return p.success ? p.data : null;"),
    { filename: "src/generated/read.ts", code: checksSuccess.files[0].source },
  ],
  invalid: [
    { code: checksSuccess.files[0].source, errors: [{ messageId: "readData" }], output: checksSuccess.fixedFiles[0].source },
    { code: returnsFallback.files[0].source, errors: [{ messageId: "useFallback" }], output: returnsFallback.fixedFiles[0].source },
    fixed("z.string()", "null"),
    fixed("z.string().trim().min(1)", "''"),
    fixed("z.string().nullable()", "null"),
    fixed("z.nullable(z.string())", "null"),
    fixed("z.string().optional().array()", "[]"),
    fixed("z.string().transform(Number).pipe(z.int())", "0"),
    fixed("z.readonly(z.string())", "''"),
    fixed("z.string().transform((text) => ({ text }))", "null"),
    fixed("z.string().transform((text) => [text] as const)", "null"),
    fixed("z.string().transform((text) => `${text}.`)", "null"),
    fixed("z.json()", "null"),
    fixed("z.xor([z.string(), z.number()])", "null"),
    fixed("z.string()", "v ?? 'a'"),
    fixed("z.literal(['a', 1])", "'a'"),
    fixed("z.literal('a')", "'b'"),
    fixed("z.coerce.number()", "0"),
    fixed("z.iso.datetime()", "''"),
    fixed("z.union([z.string(), z.number()])", "''"),
    fixed("z.discriminatedUnion('kind', [z.object({ kind: z.literal('a') })])", "[]"),
    fixed("z.string()", "(v ? 'a' : 'b')"),
    readsUndefined(ternary("z.unknown()", "undefined"), inlined("z.unknown()", "return S.safeParse(v).data;")),
    readsUndefined(
      read("z.string()", "return !p.success ? void 0 : p.data;"),
      inlined("z.string()", "return S.safeParse(v).data;"),
    ),
    readsUndefined(
      read("z.string()", "if (!p.success) return; return p.data;"),
      inlined("z.string()", "return S.safeParse(v).data;"),
    ),
    readsUndefined(
      read("z.string()", "if (p.success) { return p.data; } else { return undefined; }"),
      inlined("z.string()", "return S.safeParse(v).data;"),
    ),
    {
      name: "reports a choice of objects without a fix",
      code: "import { z } from 'zod'; const S = z.unknown().transform(() => []); export function read(v, flag) { const p = S.safeParse(v); return p.success ? p.data : flag ? { mode: 'idle' } : { mode: 'busy' }; }",
      errors: [{ messageId: "useFallback" }],
      output: null,
    },
    {
      name: "reports a filled set without a fix",
      code: "import { z } from 'zod'; const S = z.unknown().transform(() => []); export function read(v, flag) { const p = S.safeParse(v); return p.success ? p.data : new Set(['z']); }",
      errors: [{ messageId: "useFallback" }],
      output: null,
    },
    {
      name: "reports an awaited parse without a fix",
      code: "import { z } from 'zod'; const S = z.string(); export async function read(v) { const p = await S.safeParseAsync(v); return p.success ? p.data : ''; }",
      errors: [{ messageId: "useFallback" }],
      output: null,
    },
    {
      name: "standalone parse function",
      code: "import * as z from 'zod/mini'; const S = z.string(); export function read(v) { const p = z.safeParse(S, v); return p.success ? p.data : ''; }",
      errors: [{ messageId: "useFallback" }],
      output: "import * as z from 'zod/mini'; const S = z.string(); export function read(v) { return z.safeParse(S, v).data ?? ''; }",
    },
    {
      name: "parenthesizes a looser fallback",
      code: ternary("z.string()", "v || 'a'"),
      errors: [{ messageId: "useFallback" }],
      output: inlined("z.string()", "return S.safeParse(v).data ?? (v || 'a');"),
    },
    {
      name: "parenthesizes a nested conditional",
      code: ternary("z.string()", "v ? 'a' : 'b'"),
      errors: [{ messageId: "useFallback" }],
      output: inlined("z.string()", "return S.safeParse(v).data ?? (v ? 'a' : 'b');"),
    },
    {
      name: "keeps the annotation of the next variable",
      code: read("z.string()", "const text: string | null = p.success ? p.data : null; return text;"),
      errors: [{ messageId: "useFallback" }],
      output: inlined("z.string()", "const text: string | null = S.safeParse(v).data ?? null; return text;"),
    },
    {
      name: "keeps an annotated result",
      code: read("z.string()", "return p.success ? p.data : null;", "const p: Result = S.safeParse(v);"),
      errors: [{ messageId: "useFallback" }],
      output: read("z.string()", "return p.data ?? null;", "const p: Result = S.safeParse(v);"),
    },
    {
      name: "keeps the order of calls",
      code: read("z.string()", "log(); return p.success ? p.data : null;"),
      errors: [{ messageId: "useFallback" }],
      output: read("z.string()", "log(); return p.data ?? null;"),
    },
    {
      name: "keeps the order inside one statement",
      code: read("z.string()", "return show(load(), p.success ? p.data : null);"),
      errors: [{ messageId: "useFallback" }],
      output: read("z.string()", "return show(load(), p.data ?? null);"),
    },
    {
      name: "keeps the order of declarators",
      code: read("z.string()", "const a = load(), b = p.success ? p.data : null; return [a, b];"),
      errors: [{ messageId: "useFallback" }],
      output: read("z.string()", "const a = load(), b = p.data ?? null; return [a, b];"),
    },
    {
      name: "keeps a comment between the statements",
      code: read("z.string()", "/* old rows */ return p.success ? p.data : null;"),
      errors: [{ messageId: "useFallback" }],
      output: read("z.string()", "/* old rows */ return p.data ?? null;"),
    },
    {
      name: "offers no fix that loses a comment",
      code: read("z.string()", "return p.success ? p.data : /* old rows */ null;"),
      errors: [{ messageId: "useFallback" }],
      output: null,
    },
    {
      name: "keeps the other declarators",
      code: read("z.string()", "return p.success ? p.data : null;", "const a = load(v), p = S.safeParse(a);"),
      errors: [{ messageId: "useFallback" }],
      output: read("z.string()", "return p.data ?? null;", "const a = load(v), p = S.safeParse(a);"),
    },
    {
      name: "moves a call with its comment",
      code: read("z.string()", "return p.success ? p.data : null;", "const p = S.safeParse(/* raw */ v);"),
      errors: [{ messageId: "useFallback" }],
      output: inlined("z.string()", "return S.safeParse(/* raw */ v).data ?? null;"),
    },
    {
      name: "works inside a switch case",
      code: "import { z } from 'zod'; const S = z.string(); export function read(v) { switch (v) { case 1: const p = S.safeParse(v); return p.success ? p.data : null; } }",
      errors: [{ messageId: "useFallback" }],
      output: "import { z } from 'zod'; const S = z.string(); export function read(v) { switch (v) { case 1: return S.safeParse(v).data ?? null; } }",
    },
    {
      name: "works before an export",
      code: "import { z } from 'zod'; const S = z.string(); const p = S.safeParse(raw); export const text = p.success ? p.data : null;",
      errors: [{ messageId: "useFallback" }],
      output: "import { z } from 'zod'; const S = z.string(); export const text = S.safeParse(raw).data ?? null;",
    },
    ...["schema: z.ZodType<T>", "schema: z.core.$ZodType<T>", "parser: z.ZodType<T>"].map((parameter) => {
      const name = parameter.split(":")[0];
      const code = (body: string): string => `import type { z } from "zod"; export function read<T>(${parameter}, v: unknown) { ${body} }`;
      return readsUndefined(code(`const p = ${name}.safeParse(v); return p.success ? p.data : undefined;`), code(`return ${name}.safeParse(v).data;`));
    }),
    readsUndefined(
      "import type { ZodType } from 'zod'; export function read<S extends ZodType>(schema: S, v) { const p = schema.safeParse(v); return p.success ? p.data : undefined; }",
      "import type { ZodType } from 'zod'; export function read<S extends ZodType>(schema: S, v) { return schema.safeParse(v).data; }",
    ),
    readsUndefined(
      "import type { z } from 'zod'; const S: z.ZodType<Order> = makeSchema(); export function read(v) { const p = S.safeParse(v); return p.success ? p.data : undefined; }",
      "import type { z } from 'zod'; const S: z.ZodType<Order> = makeSchema(); export function read(v) { return S.safeParse(v).data; }",
    ),
    readsUndefined(
      "import { ZOrder } from './order'; export function read(v) { const p = ZOrder.safeParse(v); return p.success ? p.data : undefined; }",
      "import { ZOrder } from './order'; export function read(v) { return ZOrder.safeParse(v).data; }",
    ),
    readsUndefined(
      "import { ROW_SCHEMA } from './row'; class Reader { static { const p = ROW_SCHEMA.safeParse(v); const row = p.success ? p.data : undefined; } }",
      "import { ROW_SCHEMA } from './row'; class Reader { static { const row = ROW_SCHEMA.safeParse(v).data; } }",
    ),
    ...["{ id: 'a' }", "['a']", "['a'] as const"].map((fallback) => ({
      name: `offers no fix for ${fallback}`,
      code: ternary("z.object({ id: z.string() })", fallback),
      errors: [{ messageId: "useFallback" }],
      output: null,
    })),
    fixed("z.object({ id: z.string() })", "{}"),
    readsUndefined(
      imported("const p = OrderSchema.shape.id.safeParse(v); return p.success ? p.data : undefined;"),
      imported("return OrderSchema.shape.id.safeParse(v).data;"),
    ),
    readsUndefined(
      imported("const p = OrderSchema.safeParse(v); return p.success ? p.data : undefined;"),
      imported("return OrderSchema.safeParse(v).data;"),
    ),
    { code: imported("const p = OrderSchema.safeParse(v); return p.success ? p.data : null;"), errors: [{ messageId: "checkNull" }], output: null },
    { code: imported("const p = OrderSchema.safeParse(v); return p.success ? p.data : '';"), errors: [{ messageId: "checkFallback" }], output: null },
    {
      code: imported("const p = z.union([z.string(), OrderSchema]).safeParse(v); return p.success ? p.data : null;").replace("import", "import { z } from 'zod'; import"),
      errors: [{ messageId: "checkNull" }],
      output: null,
    },
  ],
});
