import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-query-write-over-running-fetch.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

const filename = "src/hooks/use-notes.ts";
const errors = [{ messageId: "noQueryWriteOverRunningFetch" }];
const QUERY_IMPORT = "import { QueryClient, useMutation, useQuery, useQueryClient } from \"@tanstack/react-query\";";
const inHook = (body: string, imports = QUERY_IMPORT): string => `${imports}
export function useNotes({ key, save, options, toast }) {
  const client = useQueryClient();
  ${body}
}`;
const WRITE = "client.setQueryData(key, saved);";

ruleTester().run("no-query-write-over-running-fetch", rule, {
  valid: [
    { name: "a cancel before the write", filename, code: inHook(`return async () => { const saved = await save(); await client.cancelQueries({ queryKey: key }); ${WRITE} };`) },
    { name: "an invalidation after the write", filename, code: inHook(`return async () => { const saved = await save(); ${WRITE} await client.invalidateQueries({ queryKey: key }); };`) },
    { name: "an invalidation in the outer block", filename, code: inHook(`return async () => { const saved = await save(); if (saved) { ${WRITE} } await client.invalidateQueries({ queryKey: key }); };`) },
    { name: "an invalidation in finally", filename, code: inHook(`return async () => { try { const saved = await save(); ${WRITE} } finally { await client.invalidateQueries({ queryKey: key }); } };`) },
    { name: "a check for a running fetch", filename, code: inHook(`return (saved) => { if (client.isFetching({ queryKey: key }) > 0) return; ${WRITE} };`) },
    { name: "an optimistic mutation that settles", filename, code: inHook("return useMutation({ mutationFn: save, onError: (_error, _name, before) => { client.setQueryData(key, before); }, onSettled: () => client.invalidateQueries({ queryKey: key }) });") },
    { name: "a list read that fills its entries", filename, code: inHook("return useQuery({ queryKey: key, queryFn: async () => { const list = await options.load(); for (const note of list) client.setQueryData([key, note.id], note); return list; } });") },
    { name: "a client made for one request", filename, code: `${QUERY_IMPORT}\nexport function prefetch(key, saved) { const client = new QueryClient(); ${WRITE} return client; }` },
    { name: "client state without a fetch", filename, code: inHook(`return (saved) => { ${WRITE} };`, "import { skipToken, useQueryClient } from \"@tanstack/react-query\";\nexport const draft = { queryFn: skipToken };") },
    { name: "a value that never goes stale", filename, code: inHook(`useQuery({ queryKey: key, staleTime: Infinity }); return (saved) => { ${WRITE} };`) },
    { name: "a file without TanStack Query", filename, code: inHook(`return (saved) => { ${WRITE} };`, "") },
    { name: "a test file", filename: "src/hooks/use-notes.test.ts", code: inHook(`return (saved) => { ${WRITE} };`) },
  ],
  invalid: [
    { name: "a write after a save", filename, code: inHook(`return async () => { const saved = await save(); ${WRITE} };`), errors: [{ messageId: "noQueryWriteOverRunningFetch", line: 4, column: 59 }] },
    { name: "a helper that only writes", filename, code: inHook("const remember = (saved) => client.setQueryData(key, (current) => [...current, saved]); return remember;"), errors },
    { name: "an invalidation only in the failure branch", filename, code: inHook(`return async () => { const saved = await save(); if (saved.error) { await client.invalidateQueries({ queryKey: key }); return; } ${WRITE} };`), errors },
    { name: "an invalidation only in catch", filename, code: inHook(`return async () => { try { const saved = await save(); ${WRITE} } catch { await client.invalidateQueries({ queryKey: key }); } };`), errors },
    { name: "an invalidation only in the other branch", filename, code: inHook(`return useMutation({ mutationFn: save, onSuccess: async (saved) => { if (saved.ok) { ${WRITE} } else { await client.invalidateQueries({ queryKey: key }); } } });`), errors },
    { name: "an invalidation in a later callback", filename, code: inHook(`return async () => { const saved = await save(); ${WRITE} toast(() => client.invalidateQueries({ queryKey: key })); };`), errors },
    { name: "a mutation that only invalidates on error", filename, code: inHook("return useMutation({ mutationFn: save, onSuccess: (saved) => { client.setQueryData(key, saved); }, onError: () => client.invalidateQueries({ queryKey: key }) });"), errors },
    { name: "a client passed in", filename, code: `import type { QueryClient } from "@tanstack/react-query";\nexport function rememberNote(client: QueryClient, key: string[], saved: string) { ${WRITE} }`, errors },
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-query-write-over-running-fetch"])).resolves.toBeGreaterThan(0);
});
