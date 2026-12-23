import rule from "../../src/rules/prefer-msw-over-fetch-stub.js";
import { ruleTester } from "./_tester.js";

const FILE = "client.test.ts";
const ROUTES = "(url: string) => { if (url.endsWith('/health')) return Response.json({ ok: true }); return new Response(null, { status: 404 }); }";
const VITEST = "import { vi } from 'vitest'; ";

ruleTester().run("prefer-msw-over-fetch-stub", rule, {
  valid: [
    { name: "single-response seam", filename: FILE, code: VITEST + "vi.stubGlobal('fetch', vi.fn(() => new Response(null)));" },
    { name: "injected implementation", filename: FILE, code: "const client = createClient({ fetch: " + ROUTES + " });" },
    { name: "local globalThis name", filename: FILE, code: "function setup(globalThis: Fixture) { globalThis.fetch = " + ROUTES + "; }" },
    { name: "named single-response seam", filename: FILE, code: VITEST + "const fetcher = vi.fn((url: string) => Response.json({ url })); vi.stubGlobal('fetch', fetcher);" },
    { name: "one response shape with a conditional field", filename: FILE, code: VITEST + "vi.stubGlobal('fetch', vi.fn((url: string) => Response.json({ ok: url ? 1 : 2 })));" },
    { name: "observing spy without an implementation", filename: FILE, code: VITEST + "const fetcher = vi.spyOn(globalThis, 'fetch');" },
    { name: "inner name shadowing a router", filename: FILE, code: VITEST + "const fetcher = " + ROUTES + "; function install(fetcher: typeof fetch) { vi.stubGlobal('fetch', fetcher); }" },
    { name: "conditional with one response", filename: FILE, code: VITEST + "vi.stubGlobal('fetch', vi.fn((url: string) => url ? Response.json({}) : undefined));" },
    { name: "reassigned implementation", filename: FILE, code: VITEST + "let fetcher = " + ROUTES + "; fetcher = other; vi.stubGlobal('fetch', fetcher);" },
    { name: "imported implementation", filename: FILE, code: VITEST + "import { fetcher } from './fetcher'; vi.stubGlobal('fetch', fetcher);" },
    { name: "implementation supplied as a parameter", filename: FILE, code: VITEST + "function install(fetcher: typeof fetch) { vi.stubGlobal('fetch', fetcher); }" },
  ],
  invalid: [
    { name: "global Vitest stub", filename: FILE, code: VITEST + "vi.stubGlobal('fetch', vi.fn(" + ROUTES + "));", errors: [{ messageId: "useMsw" }] },
    { name: "global property replacement", filename: FILE, code: "globalThis.fetch = " + ROUTES + ";", errors: [{ messageId: "useMsw" }] },
    { name: "global spy with implementation", filename: FILE, code: VITEST + "vi.spyOn(globalThis, 'fetch').mockImplementation(" + ROUTES + ");", errors: [{ messageId: "useMsw" }] },
    { name: "named Vitest mock", filename: FILE, code: VITEST + "const fetcher = vi.fn(" + ROUTES + "); vi.stubGlobal('fetch', fetcher);", errors: [{ messageId: "useMsw" }] },
    { name: "named handler inside a mock", filename: FILE, code: VITEST + "const route = " + ROUTES + "; vi.stubGlobal('fetch', vi.fn(route));", errors: [{ messageId: "useMsw" }] },
    { name: "declared function", filename: FILE, code: "function route(url: string) { if (url) return Response.json({}); return new Response(null); } globalThis.fetch = route;", errors: [{ messageId: "useMsw" }] },
    { name: "conditional expression body", filename: FILE, code: VITEST + "vi.stubGlobal('fetch', vi.fn((url: string) => url.endsWith('/a') ? Response.json({}) : new Response(null, { status: 404 })));", errors: [{ messageId: "useMsw" }] },
    { name: "returned conditional", filename: FILE, code: VITEST + "vi.spyOn(globalThis, 'fetch').mockImplementation(async (url) => { return url === '/a' ? Response.json({}) : new Response(null); });", errors: [{ messageId: "useMsw" }] },
  ],
});
