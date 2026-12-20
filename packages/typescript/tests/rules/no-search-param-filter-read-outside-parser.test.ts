import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-search-param-filter-read-outside-parser.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

const HEAD = "import { useSearchParams } from 'next/navigation';\n";
const OPTIONS = [{ filterKeys: ["status", "direction"], parserModules: ["src/filters/**"] }];
const read = [{ messageId: "noSearchParamFilterRead" }];

ruleTester().run("no-search-param-filter-read-outside-parser", rule, {
  valid: [
    { name: "no keys configured", code: `${HEAD}function F() { const sp = useSearchParams(); return sp.get('status'); }` },
    { name: "non-filter key", options: OPTIONS, code: `${HEAD}function F() { const sp = useSearchParams(); return sp.get('page'); }` },
    { name: "inside the parser module", options: OPTIONS, filename: "src/filters/parse.ts", code: `${HEAD}export function parse() { const sp = useSearchParams(); return sp.get('status'); }` },
    { name: "map named like search params", options: OPTIONS, code: "function F(searchParams: Map<string, string>) { return searchParams.get('status'); }" },
    { name: "dynamic key", options: OPTIONS, code: `${HEAD}function F(key: string) { const sp = useSearchParams(); return sp.get(key); }` },
    { name: "unrelated receiver", options: OPTIONS, code: "function F(store) { return store.get('status'); }" },
    { name: "hook from another module", options: OPTIONS, code: "import { useSearchParams } from './local';\nfunction F() { const sp = useSearchParams(); return sp.get('status'); }" },
    { name: "page searchParams, other key", options: OPTIONS, code: "export default async function Page({ searchParams }) { return (await searchParams).page; }" },
    { name: "test file", options: OPTIONS, filename: "filters.test.ts", code: `${HEAD}function F() { const sp = useSearchParams(); return sp.get('status'); }` },
  ],
  invalid: [
    { name: "hook binding", options: OPTIONS, code: `${HEAD}function F() { const sp = useSearchParams(); return sp.get('status'); }`, errors: read },
    { name: "has and getAll", options: OPTIONS, code: `${HEAD}function F() { const sp = useSearchParams(); return [sp.has('status'), sp.getAll('direction')]; }`, errors: [...read, ...read] },
    { name: "direct hook call", options: OPTIONS, code: `${HEAD}function F() { return useSearchParams().get('status'); }`, errors: read },
    { name: "URLSearchParams constructor", options: OPTIONS, code: "function f(search: string) { const p = new URLSearchParams(search); return p.get('direction'); }", errors: read },
    { name: "URL searchParams member", options: OPTIONS, code: "function f(request: Request) { return new URL(request.url).searchParams.get('status'); }", errors: read },
    { name: "typed parameter", options: OPTIONS, code: "function f(params: URLSearchParams) { return params.get('status'); }", errors: read },
    { name: "readonly typed parameter", options: OPTIONS, code: "function f(params: ReadonlyURLSearchParams) { return params.get('status'); }", errors: read },
    { name: "template literal key", options: OPTIONS, code: "function f(request: Request) { return request.nextUrl.searchParams.get(`status`); }", errors: read },
    { name: "searchParams destructured from a URL", options: OPTIONS, code: "function f(request: Request) { const { searchParams } = new URL(request.url); return searchParams.get('status'); }", errors: read },
    { name: "awaited page searchParams member", options: OPTIONS, code: "export default async function Page({ searchParams }) { return (await searchParams).status; }", errors: read },
    { name: "awaited page searchParams destructure", options: OPTIONS, code: "export default async function Page({ searchParams }) { const { status } = await searchParams; return status; }", errors: read },
    { name: "Object.fromEntries of params", options: OPTIONS, code: `${HEAD}function F() { const sp = useSearchParams(); const all = Object.fromEntries(sp); return all.status; }`, errors: read },
    { name: "constant key", options: OPTIONS, code: `${HEAD}const KEY = 'status';\nfunction F() { const sp = useSearchParams(); return sp.get(KEY); }`, errors: read },
    { name: "optional chain receiver", options: OPTIONS, code: "function f(params?: URLSearchParams) { return params?.get('status'); }", errors: read },
    { name: "outside a different directory", options: OPTIONS, filename: "src/components/list.tsx", code: `${HEAD}function F() { const sp = useSearchParams(); return sp.get('status'); }`, errors: read },
    { name: "globalThis URLSearchParams constructor", options: OPTIONS, code: "function f(search: string) { const p = new globalThis.URLSearchParams(search); return p.get('direction'); }", errors: read },
    { name: "destructured get method from useSearchParams", options: OPTIONS, code: `${HEAD}function F() { const { get } = useSearchParams(); return get('status'); }`, errors: read },
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-search-param-filter-read-outside-parser"])).resolves.toBeGreaterThan(0);
});
