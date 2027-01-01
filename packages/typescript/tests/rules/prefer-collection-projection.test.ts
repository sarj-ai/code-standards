import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/prefer-collection-projection.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { FIXTURES, ruleTester, RuleTester, typed } from "./_tester.js";

ruleTester().run("prefer-collection-projection", rule, {
  valid: [
    "function list(items) { return Array.from(items, project); }",
    "function headings(text: string) { return Array.from(text.matchAll(HEADING), (match) => match[0]); }",
    "async function list(items) { const values = []; for (const item of items) values.push(await project(item)); return values; }",
    "function list(items) { const values = []; for (const item of items) values.push(...expand(item)); return values; }",
    "function list(items) { const values = []; for (const item of items) { if (values.length >= cap) break; values.push(project(item)); } return values; }",
    "function list(items) { const values = []; for (const item of items) values.push(project(item, values)); return values; }",
    "function list(items, existing) { const values = []; for (const item of items) existing.push(project(item)); return values; }",
    { name: "first-match returning transformed value", code: "function lookup(items) { for (const item of items) { if (item.ok) return item.id; } return null; }" },
    { name: "first-match over Map values iterator", code: "function lookup(map: Map<string, { ok: boolean }>) { for (const item of map.values()) { if (item.ok) return item; } return null; }" },
    { name: "boolean search over Set", code: "function check(items: Set<{ active: boolean }>) { let found = false; for (const item of items) { if (item.active) { found = true; break; } } return found; }" },
    { name: "boolean loop without break", code: "function check(items: { ok: boolean }[]) { let found = false; for (const item of items) { if (item.ok) { found = true; } } return found; }" },
    { name: "object builder with side read", code: "function build(record) { const out = {}; for (const [k, v] of Object.entries(record)) { out[k] = transform(v, out); } return out; }" },
    { name: "map builder with await", code: "async function build(items) { const out = new Map(); for (const item of items) { out.set(item.id, await load(item)); } return out; }" },
  ],
  invalid: [
    { name: "fixes a module function that was only called before", code: "import path from 'node:path'; export function f(rows: string[]) { const base = path.join('a'); const out = []; for (const r of rows) { out.push(path.join(base, r)); } return out; }", output: "import path from 'node:path'; export function f(rows: string[]) { const base = path.join('a'); return Array.from(rows, (r) => path.join(base, r)); }", errors: [{ messageId: "useProjection" }] },
    { name: "leaves code alone that the edit would stop from compiling: globalNarrow", code: "declare global { var cfg: { t?: string; fn?: (s: string) => string } } export function f(rows: string[]) { if (!cfg.fn) return []; const out = []; for (const r of rows) { out.push(cfg.fn(r)); } return out; }", output: null, errors: [{ messageId: "useProjection" }] },
    { name: "leaves code alone that the edit would stop from compiling: importNarrow", code: "import { conf } from \"./modExp.js\"; export function f(rows: string[]) { if (!conf.fn) return []; const out = []; for (const r of rows) { out.push(conf.fn(r)); } return out; }", output: null, errors: [{ messageId: "useProjection" }] },
    { name: "leaves code alone that the edit would stop from compiling: anyIter", code: "export function f(rows: any) { const out = []; for (const r of rows) { out.push(r.id); } return out; }", output: null, errors: [{ messageId: "useProjection" }] },
    { name: "leaves code alone that the edit would stop from compiling: assignNarrow", code: "export function f(s: string[], o: { t?: string }) { o.t = \"q\"; const out = []; for (const r of s) { out.push(o.t.length + r); } return out; }", output: null, errors: [{ messageId: "useProjection" }] },
    { name: "leaves code alone that the edit would stop from compiling: discriminated", code: "export function f(s: string[], o: { e: { k: \"a\"; p: string } | { k: \"b\" } }) { if (o.e.k !== \"a\") return []; const out = []; for (const r of s) { out.push(o.e.p + r); } return out; }", output: null, errors: [{ messageId: "useProjection" }] },
    { name: "leaves code alone that the edit would stop from compiling: narrowDynamic", code: "export function f(rows: string[], m: Record<string, string | undefined>, k: string) { if (!m[k]) return []; const out = []; for (const r of rows) { out.push(r + m[k].length); } return out; }", output: null, errors: [{ messageId: "useProjection" }] },
    { name: "leaves code alone that the edit would stop from compiling: narrowElement", code: "export function f(rows: string[], m: Record<string, string | undefined>) { if (!m[\"a\"]) return []; const out = []; for (const r of rows) { out.push(r + m[\"a\"].length); } return out; }", output: null, errors: [{ messageId: "useProjection" }] },
    { name: "leaves code alone that the edit would stop from compiling: narrowParamProp", code: "export function f(rows: string[], o: { tenant?: { id: string } }) { if (!o.tenant) return []; const out = []; for (const r of rows) { out.push({ r, t: o.tenant.id }); } return out; }", output: null, errors: [{ messageId: "useProjection" }] },
    { name: "leaves code alone that the edit would stop from compiling: narrowReadonly", code: "export function f(rows: string[], o: { readonly t: string | null }) { if (o.t === null) return []; const out = []; for (const r of rows) { out.push(r + o.t.length); } return out; }", output: null, errors: [{ messageId: "useProjection" }] },
    { name: "leaves code alone that the edit would stop from compiling: narrowThis", code: "export class A { t: string | null = \"a\"; f(rows: string[]) { if (this.t === null) return []; const out = []; for (const r of rows) { out.push(r + this.t.length); } return out; } }", output: null, errors: [{ messageId: "useProjection" }] },
    { name: "leaves code alone that the edit would stop from compiling: unionIter", code: "export function f(rows: Set<string> | number[]) { const out = []; for (const r of rows) { out.push(r); } return out; }", output: null, errors: [{ messageId: "useProjection" }] },
    {
      name: "autofixes documented public example",
      code: "function headings(text: string) { const names = []; for (const match of text.matchAll(HEADING)) { names.push(match[0]); } return names; }",
      output: "function headings(text: string) { return Array.from(text.matchAll(HEADING), (match) => match[0]); }",
      errors: [{ messageId: "useProjection" }],
    },
    {
      name: "autofixes braceless unguarded projection loop",
      code: "function list(items: string[]) { const values = []; for (const item of items) values.push(project(item)); return values; }",
      output: "function list(items: string[]) { return Array.from(items, (item) => project(item)); }",
      errors: [{ messageId: "useProjection" }],
    },
    {
      name: "autofixes destructured array binding pattern",
      code: "function list(headers: Map<string, string>) { const keys = []; for (const [name] of headers) keys.push(name); return keys; }",
      output: "function list(headers: Map<string, string>) { return Array.from(headers, ([name]) => name); }",
      errors: [{ messageId: "useProjection" }],
    },
    {
      name: "autofixes destructured key-value tuple and object binding patterns",
      code: [
        "function pairs(entries: readonly [string, number][]) {",
        "  const out = [];",
        "  for (const [k, v] of entries) {",
        "    out.push(`${k}:${v}`);",
        "  }",
        "  return out;",
        "}",
        "function titles(items: readonly { id: string; title: string }[]) {",
        "  const out = [];",
        "  for (const { id, title } of items) {",
        "    out.push(`${id}-${title}`);",
        "  }",
        "  return out;",
        "}",
      ].join("\n"),
      output: [
        "function pairs(entries: readonly [string, number][]) {",
        "  return Array.from(entries, ([k, v]) => `${k}:${v}`);",
        "}",
        "function titles(items: readonly { id: string; title: string }[]) {",
        "  return Array.from(items, ({ id, title }) => `${id}-${title}`);",
        "}",
      ].join("\n"),
      errors: [{ messageId: "useProjection" }, { messageId: "useProjection" }],
    },
    {
      name: "parenthesizes ObjectExpression, brace-leading expressions, and SequenceExpression bodies",
      code: [
        "function objects(items: readonly string[]) { const out = []; for (const name of items) { out.push({ name }); } return out; }",
        "function typedObjects(items: readonly string[]) { const out = []; for (const name of items) { out.push({ name } as { name: string }); } return out; }",
        "function memberObjects(items: readonly string[]) { const out = []; for (const name of items) { out.push({ name }.name); } return out; }",
        "function sequences(items: readonly string[]) { const out = []; for (const name of items) { out.push((track(name), name)); } return out; }",
      ].join("\n"),
      output: [
        "function objects(items: readonly string[]) { return Array.from(items, (name) => ({ name })); }",
        "function typedObjects(items: readonly string[]) { return Array.from(items, (name) => ({ name } as { name: string })); }",
        "function memberObjects(items: readonly string[]) { return Array.from(items, (name) => ({ name }.name)); }",
        "function sequences(items: readonly string[]) { return Array.from(items, (name) => (track(name), name)); }",
      ].join("\n"),
      errors: Array.from({ length: 4 }, () => ({ messageId: "useProjection" })),
    },
    {
      name: "parenthesizes SequenceExpression iterable",
      code: "function list(prepare: () => void, items: readonly string[]) { const out = []; for (const item of (prepare(), items)) out.push(item.trim()); return out; }",
      output: "function list(prepare: () => void, items: readonly string[]) { return Array.from((prepare(), items), (item) => item.trim()); }",
      errors: [{ messageId: "useProjection" }],
    },
    {
      name: "preserves multiline projected expression verbatim",
      code: [
        "function summarize(items: readonly { id: string; total: number }[]) {",
        "  const rows = [];",
        "  for (const item of items) {",
        "    rows.push({",
        "      id: item.id,",
        "      total: item.total,",
        "    });",
        "  }",
        "  return rows;",
        "}",
      ].join("\n"),
      output: [
        "function summarize(items: readonly { id: string; total: number }[]) {",
        "  return Array.from(items, (item) => ({\n      id: item.id,\n      total: item.total,\n    }));",
        "}",
      ].join("\n"),
      errors: [{ messageId: "useProjection" }],
    },
    {
      name: "preserves CRLF endings, Unicode line separators in strings, and surrounding comments",
      code:
        "function list(items: readonly string[]) {\r\n" +
        "  const sep = \"a\u2028b\u2029c\";\r\n" +
        "  // leading\r\n" +
        "  const out = [];\r\n" +
        "  for (const item of items) {\r\n" +
        "    out.push(item + sep);\r\n" +
        "  }\r\n" +
        "  return out; // trailing\r\n" +
        "}\r\n",
      output:
        "function list(items: readonly string[]) {\r\n" +
        "  const sep = \"a\u2028b\u2029c\";\r\n" +
        "  // leading\r\n" +
        "  return Array.from(items, (item) => item + sep); // trailing\r\n" +
        "}\r\n",
      errors: [{ messageId: "useProjection" }],
    },
    {
      name: "preserves physical-line Unicode separators around statements",
      code: "function list(items: readonly string[]) {\u2028  const out = [];\u2028  for (const item of items) out.push(item);\u2028  return out;\u2029}",
      output: "function list(items: readonly string[]) {\u2028  return Array.from(items, (item) => item);\u2029}",
      errors: [{ messageId: "useProjection" }],
    },
    {
      name: "preserves ASI style when return omits semicolon",
      code: [
        "function list(items: readonly string[]) {",
        "  const out = []",
        "  for (const item of items) out.push(item)",
        "  return out",
        "}",
      ].join("\n"),
      output: [
        "function list(items: readonly string[]) {",
        "  return Array.from(items, (item) => item)",
        "}",
      ].join("\n"),
      errors: [{ messageId: "useProjection" }],
    },
    {
      name: "autofixes when Array appears only in benign reads, type positions, or unrelated scopes",
      code: [
        "type LocalArray = typeof Array;",
        "function benign(items: Array<string>, other: unknown) {",
        "  if (typeof window !== 'undefined' && Array.isArray(items) && other instanceof Array && typeof Array === 'function') {",
        "    const copy = Array.from(items);",
        "    const single = Array.of(copy.length);",
        "    const sized = new Array(single.length);",
        "    void sized;",
        "  }",
        "  const out = [];",
        "  for (const item of items) out.push(item.toUpperCase());",
        "  return out;",
        "}",
        "function shadowedSibling() {",
        "  const Array = { from: () => [] };",
        "  return Array;",
        "}",
      ].join("\n"),
      output: [
        "type LocalArray = typeof Array;",
        "function benign(items: Array<string>, other: unknown) {",
        "  if (typeof window !== 'undefined' && Array.isArray(items) && other instanceof Array && typeof Array === 'function') {",
        "    const copy = Array.from(items);",
        "    const single = Array.of(copy.length);",
        "    const sized = new Array(single.length);",
        "    void sized;",
        "  }",
        "  return Array.from(items, (item) => item.toUpperCase());",
        "}",
        "function shadowedSibling() {",
        "  const Array = { from: () => [] };",
        "  return Array;",
        "}",
      ].join("\n"),
      errors: [{ messageId: "useProjection" }],
    },
    {
      name: "bails out on guarded continue loop",
      code: "function list(items) { const values = []; for (const item of items) { if (item.hidden) continue; values.push(project(item)); } return values; }",
      output: null,
      errors: [{ messageId: "useProjection" }],
    },
    {
      name: "bails out when accumulator declaration has a type annotation",
      code: "function headings(text: string) { const names: string[] = []; for (const match of text.matchAll(HEADING)) { names.push(match[0]); } return names; }",
      output: null,
      errors: [{ messageId: "useProjection" }],
    },
    {
      name: "bails out on first-match search returning null",
      code: "function findActive(items: readonly { active: boolean }[]) { for (const item of items) { if (item.active) return item; } return null; }",
      output: null,
      errors: [{ messageId: "useFind" }],
    },
    {
      name: "bails out on first-match search returning undefined",
      code: "function findActive(items: { active: boolean }[]) { for (const item of items) { if (item.active) { return item; } } return undefined; }",
      output: null,
      errors: [{ messageId: "useFind" }],
    },
    {
      name: "bails out on boolean search loop",
      code: "function hasActive(items: readonly { active: boolean }[]) { let found = false; for (const item of items) { if (item.active) { found = true; break; } } return found; }",
      output: null,
      errors: [{ messageId: "useSome" }],
    },
    {
      name: "bails out on Object.fromEntries builder loop",
      code: "function clean(record) { const out = {}; for (const [k, v] of Object.entries(record)) { if (!v) continue; out[k] = v.trim(); } return out; }",
      output: null,
      errors: [{ messageId: "useFromEntries" }],
    },
    {
      name: "bails out on Map constructor builder loop",
      code: "function index(items) { const byId = new Map(); for (const item of items) { byId.set(item.id, item); } return byId; }",
      output: null,
      errors: [{ messageId: "useMapConstructor" }],
    },
    {
      name: "bails out when Array is locally shadowed",
      code: [
        "function localConst(items: readonly string[]) { const Array = custom; const out = []; for (const x of items) out.push(x); return out; }",
        "function paramShadow(items: readonly string[], Array: unknown) { const out = []; for (const x of items) out.push(x); return out; }",
        "function classShadow(items: readonly string[]) { class Array {} const out = []; for (const x of items) out.push(x); return out; }",
        "function fnShadow(items: readonly string[]) { function Array() {} const out = []; for (const x of items) out.push(x); return out; }",
      ].join("\n"),
      output: null,
      errors: Array.from({ length: 4 }, () => ({ messageId: "useProjection" })),
    },
    {
      name: "bails out when Array is shadowed by an import or value namespace",
      code: "import { Array } from './custom-array'; function list(items: readonly string[]) { const out = []; for (const x of items) out.push(x); return out; }",
      output: null,
      errors: [{ messageId: "useProjection" }],
    },
    {
      name: "bails out when Array is shadowed by a value namespace",
      code: "namespace Array { export const tag = 1; } function list(items: readonly string[]) { const out = []; for (const x of items) out.push(x); return out; }",
      output: null,
      errors: [{ messageId: "useProjection" }],
    },
    {
      name: "bails out when Array.from is overwritten",
      code: "Array.from = customFrom; function list(items: readonly string[]) { const out = []; for (const x of items) out.push(x); return out; }",
      output: null,
      errors: [{ messageId: "useProjection" }],
    },
    {
      name: "bails out when Array.prototype is accessed for mutation",
      code: "Array.prototype.push = customPush; function list(items: readonly string[]) { const out = []; for (const x of items) out.push(x); return out; }",
      output: null,
      errors: [{ messageId: "useProjection" }],
    },
    {
      name: "bails out when Array is passed to Object.defineProperty or aliased",
      code: "Object.defineProperty(Array, 'from', { value: customFrom }); function list(items: readonly string[]) { const out = []; for (const x of items) out.push(x); return out; }",
      output: null,
      errors: [{ messageId: "useProjection" }],
    },
    {
      name: "bails out when globalThis.Array is mutated",
      code: "globalThis.Array = CustomArray; function list(items: readonly string[]) { const out = []; for (const x of items) out.push(x); return out; }",
      output: null,
      errors: [{ messageId: "useProjection" }],
    },
    {
      name: "bails out when constructor property is accessed",
      code: "const ctor = [].constructor; function list(items: readonly string[]) { const out = []; for (const x of items) out.push(x); return out; }",
      output: null,
      errors: [{ messageId: "useProjection" }],
    },
    {
      name: "bails out when Function constructor is referenced",
      code: "const runner = new Function('return 1'); function list(items: readonly string[]) { const out = []; for (const x of items) out.push(x); return out; }",
      output: null,
      errors: [{ messageId: "useProjection" }],
    },
    {
      name: "bails out when eval is present in the file",
      code: "function list(items: readonly string[]) { const out = []; for (const x of items) out.push(x); return out; } eval('0');",
      output: null,
      errors: [{ messageId: "useProjection" }],
    },
    {
      name: "bails out when await appears in loop pattern default",
      code: "async function list(items: readonly [string | undefined][]) { const out = []; for (const [x = await fallback()] of items) out.push(x); return out; }",
      output: null,
      errors: [{ messageId: "useProjection" }],
    },
    {
      name: "bails out when comments exist inside the three-statement span",
      code: [
        "function inDecl(items: readonly string[]) { const out = [/* empty */]; for (const x of items) out.push(x); return out; }",
        "function betweenDeclAndLoop(items: readonly string[]) {\n  const out = []; // init\n  for (const x of items) out.push(x);\n  return out;\n}",
        "function inLoopBody(items: readonly string[]) {\n  const out = [];\n  for (const x of items) {\n    // transform\n    out.push(x);\n  }\n  return out;\n}",
        "function betweenLoopAndReturn(items: readonly string[]) {\n  const out = [];\n  for (const x of items) out.push(x);\n  // done\n  return out;\n}",
        "function inReturn(items: readonly string[]) { const out = []; for (const x of items) out.push(x); return /* result */ out; }",
      ].join("\n"),
      output: null,
      errors: Array.from({ length: 5 }, () => ({ messageId: "useProjection" })),
    },
    {
      name: "reports on the loop with no fix when an inline suppression comment sits above the loop",
      code: [
        "function list(items: readonly string[]) {",
        "  const out = [];",
        "  // eslint-disable-next-line @sarj/prefer-collection-projection -- intentional",
        "  for (const x of items) out.push(x);",
        "  return out;",
        "}",
      ].join("\n"),
      output: null,
      errors: [{ messageId: "useProjection", line: 4 }],
    },
  ],
});

new RuleTester({
  eslintCompat: true,
  languageOptions: { sourceType: "script", parserOptions: { lang: "js" } },
}).run("prefer-collection-projection with-statement guard", rule, {
  valid: [],
  invalid: [
    {
      name: "bails out when with statement is present",
      code: "function list(items, scope) { with (scope) { const out = []; for (const x of items) out.push(x); return out; } }",
      output: null,
      errors: [{ messageId: "useProjection" }],
    },
  ],
});

it("declares safe autofix metadata and executes the documented examples", async () => {
  expect(RULES["prefer-collection-projection"].documentation.autofix).toBe("safe");
  await expect(verifyRuleExamples(RULES["prefer-collection-projection"])).resolves.toBeGreaterThan(0);
});

ruleTester({ cwd: FIXTURES }).run("prefer-collection-projection with types", rule, typed({
  valid: [],
  invalid: [
    {
      name: "leaves a union of collections that arrives through a property",
      code: "export function labels(box: { items: string[] | number[] }) { const out = []; for (const item of box.items) { out.push(String(item)); } return out; }",
      output: null,
      errors: [{ messageId: "useProjection" }],
    },
    {
      name: "fixes one collection that arrives through a property",
      code: "export function labels(box: { items: (string | number)[] }) { const out = []; for (const item of box.items) { out.push(String(item)); } return out; }",
      output: "export function labels(box: { items: (string | number)[] }) { return Array.from(box.items, (item) => String(item)); }",
      errors: [{ messageId: "useProjection" }],
    },
  ],
}));
