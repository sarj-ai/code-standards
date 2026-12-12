import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-unvalidated-json-response-cast.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

ruleTester().run("no-unvalidated-json-response-cast", rule, {
  valid: [
    {
      name: "accepts Zod parse on response.json()",
      code: "async function load<T>(res: Response, schema: { parse: (v: unknown) => T }): Promise<T> { return schema.parse(await res.json()); }",
    },
    {
      name: "accepts Zod safeParse on JSON.parse()",
      code: "function decode<T>(raw: string, schema: { safeParse: (v: unknown) => T }): T { return schema.safeParse(JSON.parse(raw)); }",
    },
    {
      name: "accepts widening response.json() to unknown",
      code: "async function readRaw(res: Response): Promise<unknown> { return (await res.json()) as unknown; }",
    },
    {
      name: "accepts untyped Promise<unknown> return from response.json()",
      code: "async function readUnknown(res: Response): Promise<unknown> { return await res.json(); }",
    },
    {
      name: "skips test files",
      filename: "src/client.test.ts",
      code: "async function load(res: Response) { return (await res.json()) as { id: string }; }",
    },
  ],
  invalid: [
    {
      name: "rejects (await response.json()) as T",
      code: "async function load(res: Response) { return (await res.json()) as { id: string }; }",
      errors: [{ messageId: "unvalidatedJsonResponseCast" }],
    },
    {
      name: "rejects local alias cast of response.json()",
      code: "async function load(res: Response) { const body = await res.json(); return body as { id: string }; }",
      errors: [{ messageId: "unvalidatedJsonResponseCast" }],
    },
    {
      name: "rejects JSON.parse(...) as T",
      code: "function decode(raw: string) { return JSON.parse(raw) as { id: string }; }",
      errors: [{ messageId: "unvalidatedJsonParseCast" }],
    },
    {
      name: "rejects local alias cast of JSON.parse()",
      code: "function decode(raw: string) { const parsed = JSON.parse(raw); return parsed as { id: string }; }",
      errors: [{ messageId: "unvalidatedJsonParseCast" }],
    },
    {
      name: "rejects generic Promise<T> helper returning null as T",
      code: "async function request<T>(res: Response): Promise<T> { if (res.status === 204) return null as T; return schema.parse(await res.json()); }",
      errors: [{ messageId: "unvalidatedGenericJsonReturn" }],
    },
    {
      name: "rejects generic Promise<T> helper returning unvalidated response.json()",
      code: "async function request<T>(res: Response): Promise<T> { return await res.json(); }",
      errors: [{ messageId: "unvalidatedGenericJsonReturn" }],
    },
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-unvalidated-json-response-cast"])).resolves.toBeGreaterThan(0);
});
