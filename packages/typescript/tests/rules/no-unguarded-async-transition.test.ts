import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-unguarded-async-transition.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

const filename = "src/components/invite.tsx";
const inHook = (body: string, before = ""): string => `import { useTransition } from "react";
export function Invite({ send, setError, query, client }) {
  const [isPending, startTransition] = useTransition();
  ${before}
  return <button disabled={isPending} onClick={() => startTransition(${body})}>Send</button>;
}`;

ruleTester().run("no-unguarded-async-transition", rule, {
  valid: [
    { name: "every await is in a try with a catch", filename, code: inHook("async () => { try { await send(); } catch { setError(true); } finally { await client.invalidateQueries(); } }") },
    { name: "the awaited promise is caught", filename, code: inHook("async () => { await send().catch(setError); await send().catch(setError).finally(query.done); }") },
    { name: "a second then handler catches", filename, code: inHook("async () => { await send().then(query.done, setError); }") },
    { name: "error reporting awaited in the catch", filename, code: inHook("async () => { try { await send(); } catch (error) { await query.report(error); } }") },
    { name: "a refresh after the guarded write", filename, code: inHook("async () => { const result = await send().catch(setError); await query.saved(result); }") },
    { name: "allSettled never rejects", filename, code: inHook("async () => { await Promise.allSettled([send()]); }") },
    { name: "query refetches settle by default", filename, code: inHook("async () => { await query.refetch(); await client.refetchQueries({ type: \"active\" }); }") },
    { name: "no await", filename, code: inHook("async () => { setError(null); }") },
    { name: "not async", filename, code: inHook("() => { setError(null); }") },
    { name: "an await in a nested function", filename, code: inHook("async () => { query.onDone = async () => { await send(); }; }") },
    { name: "a timer promise", filename, code: inHook("async () => { await new Promise((resolve) => setTimeout(resolve, 10)); }") },
    { name: "a local helper handles its own rejection", filename, code: inHook("async () => { await save(); }", "const save = async () => { try { await send(); } catch { setError(true); } };") },
    { name: "a useCallback helper handles its own rejection", filename, code: inHook("async () => { await save(); }", "const save = useCallback(async () => { try { await send(); } catch { setError(true); } }, []);").replace("{ useTransition }", "{ useCallback, useTransition }") },
    { name: "a helper returns a caught promise", filename, code: inHook("async () => { await save(); }", "const save = () => send().catch(setError);") },
    { name: "a function declaration returns a caught promise", filename, code: inHook("async () => { await save(); }", "function save() { return send().catch(setError); }") },
    { name: "a helper returns a refetch", filename, code: inHook("async () => { await save(); }", "const save = () => { return query.refetch(); };") },
    { name: "a helper made by an unknown wrapper", filename, code: inHook("async () => { await save(); }", "const save = query.wrap(send);") },
    { name: "a helper that calls itself", filename, code: inHook("async () => { await save(); }", "async function save() { await save(); }") },
    { name: "a settled promise held in a variable", filename, code: inHook("async () => { const all = Promise.allSettled([send()]); await all; }") },
    { name: "Promise.all over refetches", filename, code: inHook("async () => { await Promise.all([client.invalidateQueries(), query.refetch()]); }") },
    { name: "Promise.all over caught promises", filename, code: inHook("async () => { await Promise.all(query.items.map((item) => send(item).catch(setError))); }") },
    { name: "Promise.all over callbacks that catch", filename, code: inHook("async () => { await Promise.all(query.items.map(async (item) => { try { await send(item); } catch { setError(item); } })); }") },
    { name: "a destructured refetch", filename, code: inHook("async () => { await refetch(); await reload(); }", "const { refetch, refetch: reload } = query;") },
    { name: "cancelling and prefetching settle", filename, code: inHook("async () => { await client.cancelQueries(); await client.prefetchQuery({}); await client.prefetchInfiniteQuery({}); }") },
    { name: "a refetch told not to throw", filename, code: inHook("async () => { await query.refetch({ throwOnError: false }); }") },
    {
      name: "a project hook that catches has the same shape",
      filename,
      code: `import { useState } from "react";
import { useActionTransition } from "@/hooks/use-action-transition";
export function Invite({ send }) {
  const [, setSent] = useState(false);
  const [, startTransition] = useActionTransition({ failure: "Could not confirm" });
  return <button onClick={() => startTransition(async () => { await send(); setSent(true); })}>Send</button>;
}`,
    },
    { name: "a test file", filename: "src/components/invite.test.tsx", code: inHook("async () => { await send(); }") },
  ],
  invalid: [
    { name: "a bare await, reported once", filename, code: inHook("async () => { await send(); await send(); }"), errors: [{ messageId: "replacesPage", line: 5, column: 84 }] },
    { name: "an expression body", filename, code: inHook("async () => await send()"), errors: [{ messageId: "replacesPage" }] },
    { name: "a try with only finally", filename, code: inHook("async () => { try { await send(); } finally { setError(null); } }"), errors: [{ messageId: "replacesPage" }] },
    { name: "a finally on the awaited promise", filename, code: inHook("async () => { await send().finally(query.done); }"), errors: [{ messageId: "replacesPage" }] },
    { name: "a refetch asked to throw", filename, code: inHook("async () => { await query.refetch({ throwOnError: true }); }"), errors: [{ messageId: "replacesPage" }] },
    { name: "a local helper that lets it through", filename, code: inHook("async () => { await save(); }", "const save = async () => { await send(); };"), errors: [{ messageId: "replacesPage" }] },
    { name: "a useCallback helper that lets it through", filename, code: inHook("async () => { await save(); }", "const save = useCallback(async () => { await send(); }, []);").replace("{ useTransition }", "{ useCallback, useTransition }"), errors: [{ messageId: "replacesPage" }] },
    { name: "a helper returns a promise nobody catches", filename, code: inHook("async () => { await save(); }", "const save = () => send();"), errors: [{ messageId: "replacesPage" }] },
    { name: "Promise.all with one unsafe promise", filename, code: inHook("async () => { await Promise.all([query.refetch(), send()]); }"), errors: [{ messageId: "replacesPage" }] },
    { name: "Promise.all over callbacks that let it through", filename, code: inHook("async () => { await Promise.all(query.items.map((item) => send(item))); }"), errors: [{ messageId: "replacesPage" }] },
    { name: "a list filled by pushes", filename, code: inHook("async () => { const sends = []; for (const item of query.items) sends.push(send(item)); await Promise.all(sends); }"), errors: [{ messageId: "replacesPage" }] },
    { name: "a destructured refetch asked to throw", filename, code: inHook("async () => { await refetch({ throwOnError: true }); }", "const { refetch } = query;"), errors: [{ messageId: "replacesPage" }] },
    { name: "for await", filename, code: inHook("async () => { for await (const row of send()) setError(row); }"), errors: [{ messageId: "replacesPage" }] },
    {
      name: "the standalone starter fails silently",
      filename,
      code: `import * as React from "react";
import { startTransition as begin } from "react";
export function Invite({ send }) {
  return <button onBlur={() => React.startTransition(async () => { await send(); })} onClick={() => begin(async () => { await send(); })}>Send</button>;
}`,
      errors: [{ messageId: "failsSilently" }, { messageId: "failsSilently" }],
    },
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-unguarded-async-transition"])).resolves.toBeGreaterThan(0);
});
