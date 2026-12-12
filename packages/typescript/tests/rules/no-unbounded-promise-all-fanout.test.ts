// vitest: shared-module-graph
import rule from "../../src/rules/no-unbounded-promise-all-fanout.js";
import { ruleTester } from "./_tester.js";

ruleTester().run("no-unbounded-promise-all-fanout", rule, {
  valid: [
    {
      name: "concurrency limiter inside callback",
      code: "async function load(ids: string[], limit: <T>(fn: () => Promise<T>) => Promise<T>) { return Promise.all(ids.map((id) => limit(() => fetchItem(id)))); }",
    },
    {
      name: "semaphore run method inside callback",
      code: "async function load(ids: string[]) { return Promise.all(ids.map(async (id) => semaphore.run(() => fetchItem(id)))); }",
    },
    {
      name: "statically small array literal",
      code: "async function load() { return Promise.all(['a', 'b', 'c'].map(async (k) => fetchItem(k))); }",
    },
    {
      name: "statically small const array",
      code: "const FILES = ['a.js', 'b.js'] as const; async function load() { return Promise.all(FILES.map((file) => readFile(file))); }",
    },
    {
      name: "explicit slice window",
      code: "async function load(ids: string[]) { return Promise.all(ids.slice(0, 5).map((id) => fetchItem(id))); }",
    },
    {
      name: "explicit chunked for-of loop",
      code: "async function load(chunks: string[][]) { for (const chunk of chunks) { await Promise.all(chunk.map((id) => fetchItem(id))); } }",
    },
    {
      name: "explicit sliced batch loop",
      code: "async function load(items: string[]) { for (let i = 0; i < items.length; i += 10) { const part = items.slice(i, i + 10); await Promise.all(part.map((id) => fetchItem(id))); } }",
    },
    {
      name: "fixed Promise.all tuple without map",
      code: "async function load(a: string, b: string) { return Promise.all([fetchItem(a), fetchItem(b)]); }",
    },
    {
      name: "test file excluded",
      filename: "tests/users.test.ts",
      code: "async function load(ids: string[]) { return Promise.all(ids.map((id) => fetchItem(id))); }",
    },
  ],
  invalid: [
    {
      name: "unbounded Promise.all async map",
      code: "async function load(ids: string[]) { return Promise.all(ids.map(async (id) => fetchItem(id))); }",
      errors: [{ messageId: "unboundedFanout" }],
    },
    {
      name: "unbounded Promise.allSettled map",
      code: "async function load(rows: Item[]) { return Promise.allSettled(rows.map((row) => syncRow(row))); }",
      errors: [{ messageId: "unboundedFanout" }],
    },
    {
      name: "large static literal exceeds small ceiling",
      code: "async function load() { return Promise.all([1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11].map((id) => fetchItem(id))); }",
      errors: [{ messageId: "unboundedFanout" }],
    },
    {
      name: "unbounded spread copy map",
      code: "async function load(ids: Set<string>) { return Promise.all([...ids].map((id) => fetchItem(id))); }",
      errors: [{ messageId: "unboundedFanout" }],
    },
  ],
});
