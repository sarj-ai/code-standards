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
  ],
  invalid: [
    { name: "global Vitest stub", filename: FILE, code: VITEST + "vi.stubGlobal('fetch', vi.fn(" + ROUTES + "));", errors: [{ messageId: "useMsw" }] },
    { name: "global property replacement", filename: FILE, code: "globalThis.fetch = " + ROUTES + ";", errors: [{ messageId: "useMsw" }] },
    { name: "global spy with implementation", filename: FILE, code: VITEST + "vi.spyOn(globalThis, 'fetch').mockImplementation(" + ROUTES + ");", errors: [{ messageId: "useMsw" }] },
  ],
});
