import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-manual-async-state-triplet.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

const loader = (state: string, effect: string, rest = ""): string => `import { useEffect, useState } from 'react'; export function Runs() { const [runs, setRuns] = useState([]); const [loading, setLoading] = useState(true); ${state} useEffect(() => { ${effect} }, []); ${rest} return { runs, loading }; }`;
const FAILED = "const [failed, setFailed] = useState(false);";

ruleTester().run("no-manual-async-state-triplet", rule, {
  valid: [
    { name: "a failed flag of another action", filename: "src/runs.tsx", code: loader(FAILED, "fetchRuns().then(setRuns); fetchRuns().then((next) => { setRuns(next); setLoading(false); });", "async function remove() { try { await drop(); } catch { setFailed(true); } }") },
    { name: "a list of failed items", filename: "src/runs.tsx", code: loader("const [failed, setFailed] = useState([]);", "fetchRuns().then((next) => { setRuns(next); setFailed(next.failed); setLoading(false); });") },
    { name: "a failed flag without the loading flag", filename: "src/runs.tsx", code: loader(FAILED, "fetchRuns().then((next) => setRuns(next)).catch(() => setFailed(true));") },
    { name: "a flag that only starts with failed", filename: "src/runs.tsx", code: loader("const [failedOnly, setFailedOnly] = useState(false);", "fetchRuns().then((next) => { setRuns(next); setFailedOnly(false); setLoading(false); });") },
    {
      name: "uses useQuery instead of manual state triplet",
      filename: "src/components/voices.tsx",
      code: "import { useQuery } from '@tanstack/react-query'; export function Voices() { const { data, isLoading, error } = useQuery(opts); return <div>{isLoading ? '...' : error ? 'err' : data}</div>; }",
    },
    {
      name: "event-driven async submit handler without async useEffect",
      filename: "src/components/form.tsx",
      code: "import { useState } from 'react'; export function Form() { const [result, setResult] = useState(null); const [isLoading, setIsLoading] = useState(false); const [error, setError] = useState<string | null>(null); async function submit() { setIsLoading(true); try { setResult(await save()); } catch { setError('fail'); } finally { setIsLoading(false); } } return <button type='button' onClick={submit}>{isLoading ? '...' : error ?? result}</button>; }",
    },
    {
      name: "synchronous useEffect with unrelated loading/error state",
      filename: "src/components/panel.tsx",
      code: "import { useEffect, useState } from 'react'; export function Panel({ title }: { title: string }) { const [value, setValue] = useState(''); const [isLoading] = useState(false); const [error] = useState<string | null>(null); useEffect(() => { setValue(title); }, [title]); return <div>{isLoading ? '' : error ?? value}</div>; }",
    },
  ],
  invalid: [
    ...["failed", "isFailed", "hasFailed", "loadFailed", "fetchFailed", "requestFailed", "queryFailed", "listFailed"].map((name) => ({
      name: `an effect that sets ${name}`,
      filename: "src/runs.tsx",
      code: loader(`const [${name}, setProblem] = useState(false);`, "fetchRuns().then((next) => setRuns(next)).catch(() => setProblem(true)).finally(() => setLoading(false));"),
      errors: [{ messageId: "manualAsyncStateTriplet" }],
    })),
    {
      name: "a failed flag beside an error slot counts as data",
      filename: "src/runs.tsx",
      code: "import { useEffect, useState } from 'react'; export function Save() { const [failed, setFailed] = useState(false); const [loading, setLoading] = useState(true); const [error, setError] = useState(null); useEffect(() => { ping().then(() => { setFailed(false); setLoading(false); }); }, []); return { failed, loading, error, setError }; }",
      errors: [{ messageId: "manualAsyncStateTriplet" }],
    },
    {
      name: "async IIFE useEffect updating data, loading, and error",
      filename: "src/components/voices.tsx",
      code: "import { useEffect, useState } from 'react'; export function Voices() { const [items, setItems] = useState([]); const [loading, setLoading] = useState(false); const [error, setError] = useState<string | null>(null); useEffect(() => { let cancelled = false; (async () => { setLoading(true); try { const next = await loadItems(); if (!cancelled) setItems(next); } catch (e) { if (!cancelled) setError(String(e)); } finally { if (!cancelled) setLoading(false); } })(); return () => { cancelled = true; }; }, []); return <div>{loading ? '...' : error ?? items.length}</div>; }",
      errors: [{ messageId: "manualAsyncStateTriplet" }],
    },
    {
      name: "promise .then chain in useEffect updating data and error with loading state",
      filename: "src/components/runs.tsx",
      code: "import { useEffect, useState } from 'react'; export function Runs() { const [runs, setRuns] = useState([]); const [isFetching, setIsFetching] = useState(true); const [loadError, setLoadError] = useState<string | null>(null); useEffect(() => { fetchRuns().then((res) => setRuns(res)).catch((err) => setLoadError(String(err))).finally(() => setIsFetching(false)); }, []); return <div>{isFetching ? '...' : loadError ?? runs.length}</div>; }",
      errors: [{ messageId: "manualAsyncStateTriplet" }],
    },
    {
      name: "useEffect delegating to component-scoped async helper function",
      filename: "src/components/voices.tsx",
      code: "import { useEffect, useState } from 'react'; export function Voices() { const [items, setItems] = useState([]); const [loading, setLoading] = useState(false); const [error, setError] = useState<string | null>(null); async function load() { setLoading(true); try { setItems(await loadItems()); } catch (e) { setError(String(e)); } finally { setLoading(false); } } useEffect(() => { void load(); }, []); return <div>{loading ? '...' : error ?? items.length}</div>; }",
      errors: [{ messageId: "manualAsyncStateTriplet" }],
    },
    {
      name: "useEffect delegating to useCallback-wrapped async helper",
      filename: "src/components/voices.tsx",
      code: "import { useCallback, useEffect, useState } from 'react'; export function Voices() { const [items, setItems] = useState([]); const [loading, setLoading] = useState(false); const [error, setError] = useState<string | null>(null); const load = useCallback(async () => { setLoading(true); try { setItems(await loadItems()); } catch (e) { setError(String(e)); } finally { setLoading(false); } }, []); useEffect(() => { void load(); }, [load]); return <div>{loading ? '...' : error ?? items.length}</div>; }",
      errors: [{ messageId: "manualAsyncStateTriplet" }],
    },
    {
      name: "for-await-of loop and computed React hooks updating triplet",
      filename: "src/components/voices.tsx",
      code: "import * as React from 'react'; export function Voices() { const [items, setItems] = React['useState']([]); const [loading, setLoading] = React['useState'](false); const [error, setError] = React['useState']<string | null>(null); React['useEffect'](() => { void (async () => { setLoading(true); try { for await (const chunk of streamItems()) setItems(chunk); } catch (e) { setError(String(e)); } finally { setLoading(false); } })(); }, []); return <div>{loading ? '...' : error ?? items.length}</div>; }",
      errors: [{ messageId: "manualAsyncStateTriplet" }],
    },
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-manual-async-state-triplet"])).resolves.toBeGreaterThan(0);
});
