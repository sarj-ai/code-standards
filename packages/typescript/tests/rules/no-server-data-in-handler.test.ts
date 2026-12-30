import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

import { afterAll, expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import effectRule from "../../src/rules/no-server-data-in-effect.js";
import rule from "../../src/rules/no-server-data-in-handler.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

const root = mkdtempSync(join(tmpdir(), "server-data-in-handler-"));
for (const [name, dependencies] of Object.entries({ plain: { react: "19.0.0" }, query: { "@tanstack/react-query": "5.0.0" } })) {
  mkdirSync(join(root, name));
  writeFileSync(join(root, name, "package.json"), JSON.stringify({ dependencies }));
}
afterAll(() => { rmSync(root, { recursive: true }); });

const IMPORTS = `import React, { useCallback, useEffect, useReducer, useRef, useState, useTransition } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { getRow, getRows, saveRow, sleep } from "./actions";
import { captureError } from "@/lib/errors";
import { useActionTransition } from "@/hooks/use-action-transition";
`;
const file = (code: string, folder = "query", name = "view.tsx") => ({ code: IMPORTS + code, filename: join(root, folder, name) });
const component = (body: string, outside = "") => `${outside}
function View({ id, initialRows, onRows, reads, loadIds }) {
  const [rows, setRows] = useState(null);
  const [open, setOpen] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(null);
  const [view, setView] = useState({ status: "idle" });
  const [byId, setById] = useState({});
  const [pending, startLoading] = useTransition();
  const form = useForm();
  const newest = useRef(0);
  const player = useRef(null);
  ${body}
}`;
const handler = (body: string, outside = "") => component(`const show = async (rowId) => { ${body} }; return <button onClick={() => { show(id); }} />;`, outside);
const exposed = (body: string) => component(`const show = async (rowId) => { ${body} }; return show;`);
const RETURNED_LOAD = "setLoading(true); const found = await getRows(rowId); setRows(found); return found;";
const ODD_KEYS = ["C++", "(", "*", "?q", "a-b c", "\\\\", "[x]", "a/b", "$", "^", "{1}", "|"];
const chain = (start: string) => `const step0 = () => ${start};${Array.from({ length: 25 }, (_, index) => `const step${index + 1} = () => ${start}.then(step${index}).then(step${index});`).join("")}`;
const LOAD = "setLoading(true); setRows(await getRows(rowId)); setLoading(false);";
const GUARD = "const request = ++newest.current;";
const accepted = (name: string, code: string, folder?: string, path?: string) => ({ name, ...file(code, folder, path) });
const reported = (name: string, code: string, read = "getRows") => ({ name, ...file(code), errors: [{ messageId: "useQuery", data: { read } }] });

ruleTester({ lang: "tsx" }).run("no-server-data-in-handler", rule, {
  valid: [
    accepted("a package without a query library", handler(LOAD), "plain"),
    accepted("a test file", handler(LOAD), "query", "view.test.tsx"),
    accepted("a selection that a query loads", component("const rowsQuery = useQuery({ queryKey: ['rows', open], queryFn: () => getRows(id), enabled: open }); return <button onClick={() => { setOpen(true); }} />;")),
    accepted("no loading, error or request order", handler("setRows(await getRows(rowId));")),
    accepted("only a flag from the answer", handler("setLoading(true); await getRows(rowId); setLoading(false); setOpen(true);")),
    accepted("only the error of the answer", handler("setLoading(true); const found = await getRows(rowId); setError(found.error);")),
    accepted("a refresh that also returns the answer to its caller", component(`const read = useCallback(async (rowId) => { const [found] = await Promise.all([getRows(rowId), loadIds ? loadIds() : none]); return found; }, []); const show = async (rowId) => { ${GUARD} const found = await read(rowId); if (request === newest.current) setRows(found); return found; }; return { show };`)),
    accepted("a handler returned directly", exposed(RETURNED_LOAD)),
    accepted("a handler stores and returns static fields through type assertions", exposed("setLoading(true); const found = await getRows(rowId); setRows(found['page']!.items); return (found as Result).page.count;")),
    accepted("a preview returning a different field of the same answer", component("const draw = async () => { const found = await getRows(id); startLoading(() => { setRows(found.title); }); return found.rows; }; return { preview: draw, rows };")),
    accepted("a comparison with something other than a ref", handler("const found = await getRows(rowId); if (rowId === props.current) setRows(found);")),
    accepted("a comparison with a current value that is no ref", component("const box = useBox(0); const show = async (rowId) => { const found = await getRows(rowId); if (rowId === box.current) setRows(found); };")),
    accepted("a comparison with a ref that holds an id", component("const shownId = useRef(id); const show = async (rowId) => { const found = await getRows(rowId); if (rowId === shownId.current) setRows(found); };")),
    accepted("a comparison with a ref that starts as an empty id", component("const shownId = useRef(''); const show = async (rowId) => { const found = await getRows(rowId); if (rowId === shownId.current) setRows(found); };")),
    accepted("a reducer", component("const [list, dispatch] = useReducer(reduce, null); const show = async () => { setLoading(true); dispatch({ type: 'loaded', rows: await getRows(id) }); };")),
    accepted("a draft that people edit", component("const [draft, setDraft] = useState(null); const edit = async () => { setLoading(true); setDraft(await getRow(id)); }; return <button onClick={edit} />;")),
    accepted("a list that people shorten afterwards", component("const show = async () => { setLoading(true); setRows(await getRows(id)); }; return <><button onClick={show} /><button onClick={() => { setRows((before) => before.filter((row) => row !== id)); }} /></>;")),
    accepted("a list that people shorten without an updater", component("const show = async () => { setLoading(true); setRows(await getRows(id)); }; return <><button onClick={show} /><button onClick={() => { setRows(rows.slice(1)); }} /></>;")),
    accepted("a map that people switch afterwards", component("const show = async () => { setLoading(true); setRows(new Map(await getRows(id))); }; const toggle = (key) => { setRows((before) => new Map(before).set(key, true)); }; return <><button onClick={show} /><button onClick={toggle} /></>;")),
    accepted("fields that people type in", component("const [name, setName] = useState(''); const show = async () => { setLoading(true); const found = await getRow(id); setName(found.name); }; return <><button onClick={show} /><input value={name} onChange={(event) => { setName(event.target.value); }} /></>;")),
    accepted("a receiver that gets nothing from this handler", component("const receive = (found) => { setRows(found); }; const store = async () => { receive(await getRows(id)); await saveRow(id); }; const clear = async () => { setLoading(true); receive(null); await getRow(id); }; return <><button onClick={store} /><button onClick={clear} /></>;")),
    accepted("a question to the person about the answer", handler("setLoading(true); const found = await getRows(rowId); setRows(found); await new Promise((resolve) => { setView({ resolve }); });")),
    accepted("a word about progress in a filter", handler("const found = await getRows(rowId); setRows(found.filter((row) => row.status === 'pending'));")),
    accepted("a save", handler("setLoading(true); setRows(await saveRow(rowId)); setLoading(false);")),
    accepted("a save after the read", handler("setLoading(true); const found = await getRows(rowId); setRows(found); await saveRow(rowId); setLoading(false);")),
    accepted("a save that nobody awaits", handler(`${LOAD} startTransition(() => saveRow(rowId));`)),
    accepted("a mutation of a hook", component("const mutation = useMutation({ mutationFn: saveRow }); const show = async (rowId) => { setLoading(true); mutation.mutate(rowId); setRows(await getRows(rowId)); };")),
    accepted("a save among several awaited calls", handler("setLoading(true); const [, found] = await Promise.all([api.touch(rowId), getRows(rowId)]); setRows(found);")),
    accepted("a save behind a condition", handler("setLoading(true); await (open ? api.touch(rowId) : null); setRows(await getRows(rowId));")),
    accepted("a save in a chain", handler("setLoading(true); setRows(await getRows(rowId)); api.touch(rowId).catch(captureError);")),
    accepted("a save in a function that the handler calls", component("const store = async () => { await saveRow(id); }; const show = async () => { setLoading(true); const found = await getRows(id); setRows(found); await store(); }; return <button onClick={show} />;")),
    accepted("a POST", handler("setLoading(true); const response = await fetch('/api/rows', { method: 'POST' }); setRows(await getRows(rowId));")),
    accepted("a check that asks before a save", component("const confirm = async () => { setError(null); const found = await getRows(id); const yes = await new Promise((resolve) => { setView({ resolve, found }); }); setView({ status: 'idle' }); return yes; }; return <Form onSubmit={async () => { if (await confirm()) await saveRow(id); }} />;")),
    accepted("a check before a save", component("const check = async () => { setLoading(true); const found = await getRows(id); setRows(found); return found.length === 0; }; return <Form onSubmit={async () => { if (await check()) await saveRow(id); }} />;")),
    accepted("polling", handler("setLoading(true); for (;;) { setRows(await getRows(rowId)); await sleep(500); }")),
    accepted("a form that takes the answer", handler("setLoading(true); const found = await getRows(rowId); setRows(found); form.reset(found);")),
    accepted("a form state that takes the answer", component("const show = async () => { setLoading(true); setRows(await getRows(id)); setLoading(false); }; return <Editor rows={rows} onChange={setRows} onOpen={show} />;")),
    accepted("a second state that people edit", component("const show = async () => { setLoading(true); const found = await getRows(id); setView({ status: 'loaded', found }); setRows(found); }; return { rows, setRows, show };")),
    accepted("a player that takes the answer", handler("setLoading(true); const found = await getRow(rowId); setRows(found); player.current.src = found.link;")),
    accepted("a page that opens", handler("setLoading(true); const found = await getRow(rowId); setRows(found); window.open(found.link);")),
    accepted("a parent that takes the answer", handler("setLoading(true); const found = await getRows(rowId); setRows(found); onRows(found);")),
    accepted("the next page added in an updater", handler("setLoading(true); const found = await getRows(rowId); setRows((before) => [...before, ...found]);")),
    accepted("the next page added to the state", handler("setLoading(true); const found = await getRows(rowId); setRows([...rows, ...found]);")),
    accepted("the next page and its cursor", component("const [cursor, setCursor] = useState(null); const more = async () => { setLoading(true); const found = await getRows(cursor); setRows((before) => [...before, ...found.rows]); setCursor(found.cursor); }; return <button onClick={more} />;")),
    accepted("the next page of one group", handler("setLoading(true); const current = byId[rowId]; const found = await getRows(rowId); setById((before) => ({ ...before, [rowId]: [...current, ...found] }));")),
    accepted("a merged list in a constant", handler("setLoading(true); const found = await getRows(rowId); const merged = mergeRows(rows, found); setRows(merged);")),
    accepted("polling with a wait of the file", handler("setLoading(true); await pause(500); setRows(await getRows(rowId));", "const pause = (time) => new Promise((resolve) => { setTimeout(resolve, time); });")),
    accepted("one row replaced", handler("setLoading(true); const fresh = await getRow(rowId); setRows((before) => before.map((row) => row.id === rowId ? fresh : row));")),
    accepted("a refresh of rows that came as a prop", component("const [shown, setShown] = useState(initialRows ?? []); const refresh = async () => { setLoading(true); setShown(await getRows(id)); }; return <button onClick={refresh} />;")),
    accepted("refetch of a query", component("const query = useQuery(options); const refresh = async () => { setLoading(true); const { data } = await query.refetch(); setRows(data); };")),
    accepted("a loader that an effect starts", component(`const load = async (rowId) => { ${LOAD} }; useEffect(() => { load(id); }, [id]); return <button onClick={load} />;`)),
    accepted("a loader that an effect starts through another function", component(`const load = async (rowId) => { ${LOAD} }; const again = () => load(id); useEffect(() => { const timer = setTimeout(() => { again(); }, 10); return () => clearTimeout(timer); }, [id]);`)),
    accepted("a function inside an effect", component(`useEffect(() => { const load = async (rowId) => { ${LOAD} }; load(id); }, [id]);`)),
    accepted("the function of a query", component(`const load = async (rowId) => { ${LOAD} }; useQuery({ queryKey: [id], queryFn: load });`)),
    accepted("the function of a mutation", component(`useMutation({ mutationFn: async (rowId) => { ${LOAD} } });`)),
    accepted("writes that each run the one before twice", component(`${chain("saveRow(id)")} const show = async () => { setLoading(true); setRows(await step25()); }; return <button onClick={show} />;`)),
    accepted("two handlers that call each other", component("const first = async () => { setLoading(true); await second(); }; const second = async () => { await first(); };")),
    accepted("a callback that wraps itself", component("const load = useCallback(load, []); const show = async () => { setLoading(true); await load(); };")),
    accepted("a handler that hands itself to then", component("const show = () => { setLoading(true); getRows(id).then(show); };")),
  ],
  invalid: [
    reported("a loading flag", handler(LOAD)),
    reported("an error state", handler("try { setRows(await getRows(rowId)); } catch (caught) { setError(caught); }")),
    reported("a request counter", handler(`${GUARD} const found = await getRows(rowId); if (request === newest.current) setRows(found);`)),
    reported("a counter compared the other way round", handler(`${GUARD} const found = await getRows(rowId); if (newest.current !== request) return; setRows(found);`)),
    reported("a transition", component("const show = () => { setOpen(true); startLoading(async () => { setRows(await getRows(id).catch(() => null)); }); }; return <button onClick={show} />;")),
    reported("a transition of an own hook", component("const { startAction } = useActionTransition({}); const show = () => { startAction(async () => { const found = await getRows(id); setView('error' in found ? { status: 'failed', error: found.error } : { status: 'loaded', rows: found.data }); }); }; return <button onClick={show} />;")),
    reported("a status in one state", handler("setView({ status: 'loading' }); const found = await getRows(rowId); setView({ status: 'ready', found });")),
    reported("a status as a word", handler("setOpen('loading'); setRows(await getRows(rowId));")),
    reported("then", handler("setLoading(true); getRows(rowId).then(setRows).catch(captureError);")),
    reported("then with a callback", handler("setLoading(true); getRows(rowId).then((found) => { setRows(found); });")),
    reported("an answer for each row", component("const show = (rowId) => { setById((before) => ({ ...before, [rowId]: { status: 'loading' } })); const load = async () => { const found = await getRows(rowId); setById((before) => ({ ...before, [rowId]: { ...before[rowId], found } })); }; load().catch(() => { setById((before) => ({ ...before, [rowId]: { status: 'error' } })); }); }; return <button onClick={show} />;")),
    reported("a helper returns data to a storage-only handler", component(`const read = useCallback(async (rowId) => { const [found] = await Promise.all([getRows(rowId), loadIds ? loadIds() : none]); return found; }, []); const show = async (rowId) => { ${GUARD} const found = await read(rowId); if (request === newest.current) setRows(found); }; return { show };`)),
    reported("a button discards the returned answer", component(`const show = async (rowId) => { ${RETURNED_LOAD} }; return <button onClick={show} />;`)),
    reported("a caller discards the answer", handler(RETURNED_LOAD)),
    reported("a caller only handles rejection", component(`const show = async (rowId) => { ${RETURNED_LOAD} }; return <button onClick={() => { show(id).catch(captureError); }} />;`)),
    reported("a caller awaits completion without using the answer", component(`const show = async (rowId) => { ${RETURNED_LOAD} }; return <button onClick={async () => { await show(id); }} />;`)),
    reported("only a nested function returns the handler", component(`const show = async (rowId) => { ${RETURNED_LOAD} }; const inner = () => { return { show }; }; return { inner };`)),
    reported("the handler returns only an unrelated value", exposed("setLoading(true); const found = await getRows(rowId); setRows(found); return rowId;")),
    reported("only an inner callback returns the answer", exposed("setLoading(true); const found = await getRows(rowId); setRows(found); const preview = () => { return found; };")),
    reported("the handler returns the void setter result", exposed("setLoading(true); const found = await getRows(rowId); return setRows(found);")),
    reported("the returned binding was reassigned", exposed("setLoading(true); let found = await getRows(rowId); setRows(found); found = []; return found;")),
    reported("the handler returns another call of the same helper", component("const read = async (key) => getRows(key); const show = async () => { setLoading(true); const found = await read(id); setRows(found); const other = await read(2); return other; }; return { show };")),
    reported("only the first of two stored reads is returned", exposed("setLoading(true); const found = await getRows(rowId); setRows(found); setView(await getRow(rowId)); return found;"), "getRow"),
    reported("the setter wraps the returned answer with another read", exposed("setLoading(true); const answer = await getRow(rowId); setView({ answer, rows: await getRows(rowId) }); return answer;"), "getRow"),
    reported("the setter indexes the returned answer with another read", exposed("setLoading(true); const answer = await getRow(rowId); setRows(answer[await getRows(rowId)]); return answer;"), "getRow"),
    reported("a handler written in the markup", component(`return <button onClick={async () => { ${LOAD.replaceAll("rowId", "id")} }} />;`)),
    reported("a handler in a list", component("return <ul>{loadIds.map((rowId) => <li key={rowId} onClick={async () => { setLoading(true); setRows(await getRows(rowId)); }} />)}</ul>;")),
    reported("a loader that two handlers call", component(`const load = async (rowId) => { ${LOAD} }; return <Picker onOpen={async () => { setOpen(true); await load(id); }} onChange={async (value) => { setOpen(value); await load(value); }} />;`)),
    reported("a loader that also runs after a save", component(`const load = async (rowId) => { ${LOAD} }; return <><button onClick={() => load(id)} /><button onClick={async () => { await saveRow(id); await load(id); }} /></>;`)),
    reported("a loader beside another effect", component(`useEffect(() => { document.title = id; }, [id]); const load = async (rowId) => { ${LOAD} }; return <button onClick={load} />;`)),
    reported("an answer whose body is read", handler("setLoading(true); const response = await fetch(`/api/rows/${rowId}`); setRows(await response.json());"), "fetch"),
    reported("a read of a prop", handler("setLoading(true); const found = await reads.getRows({ rowId }); setRows(found.data);")),
    reported("an error that is reported", handler("try { setLoading(true); setRows(await getRows(rowId)); } catch (caught) { await captureError(caught); }")),
    reported("the answer in a log", handler(`${GUARD} const found = await getRows(rowId); if (request === newest.current) setRows(found); console.info(found);`)),
    reported("a local list filled with the answer", handler("setLoading(true); const found = await getRows(rowId); const names = new Map(); names.set(rowId, found); setRows(found);")),
    reported("state of the function around a component", `function Outer() { const [rows, setRows] = useState(null); return function Inner() { const [open, setOpen] = useState(false); const show = async () => { setRows({ loading: true }); setRows(await getRows(1)); }; return <button onClick={show} />; }; }`),
    reported("an answer whose property has the name of the state", handler("setLoading(true); const found = await getRows(rowId); setRows(found.rows);")),
    reported("a first state whose property has the name of a prop", component(`const [shown, setShown] = useState(EMPTY.id); const show = async () => { setLoading(true); setShown(await getRows(id)); }; return <button onClick={show} />;`)),
    reported("a helper of the file that is awaited", handler("setLoading(true); const found = await getRows(rowId); setRows(await toView(found));", "async function toView(found) { return found.items; }")),
    reported("a project helper around the answer", handler("setLoading(true); const found = await getRows(rowId); const named = captureNames(found); const view = getView(named); setRows(sortRows(view));", 'import { captureNames, getView, sortRows } from "./view";')),
    reported("a list of handlers, one of which saves", component("return loadIds.map((rowId) => ({ show: async () => { setLoading(true); setRows(await getRows(rowId)); }, save: async () => { await saveRow(rowId); } }));")),
    reported("the answer beside a copied constant list", handler("setLoading(true); const found = await getRows(rowId); setRows({ found, columns: [...COLUMNS] });")),
    reported("a cycle that ends in a read", component("const first = () => open ? second() : getRows(id); const second = () => getRow(id).then(first); const show = async () => { setLoading(true); setRows(await getRow(id).then(second)); }; return <button onClick={show} />;")),
    ...ODD_KEYS.map((key) => reported(`a key named ${key}`, handler(`setLoading(true); setRows(await getRows(reads["${key}"]));`))),
    reported("functions that each run the one before twice", component(`${chain("getRows(id)")} const show = async () => { setLoading(true); setRows(await step25()); }; return <button onClick={show} />;`)),
    reported("a render function with a save button", component("const renderRow = (rowId) => <><button onClick={async () => { setLoading(true); setRows(await getRows(rowId)); }} /><button onClick={() => saveRow(rowId)} /></>; return <List render={renderRow} />;")),
    reported("two answers stored by a loader that two handlers call", component("const load = async () => { setLoading(true); const [found, first] = await Promise.all([getRows(id), getRow(id)]); setRows(found); setView({ status: 'loaded', first }); }; return <><button onClick={() => { load(); }} /><button onClick={() => { setOpen(true); load(); }} /></>;")),
    reported("state set to nothing elsewhere", component(`const load = async (rowId) => { ${LOAD} }; return <><button onClick={load} /><button onClick={() => { setRows(null); }} /></>;`)),
    reported("a setter listed as a dependency", component(`const load = useCallback(async (rowId) => { ${LOAD} }, [setRows]); return <button onClick={load} />;`)),
    { name: "two handlers", ...file(component("const first = async () => { setLoading(true); setRows(await getRows(id)); }; const second = async () => { setLoading(true); setView(await getRow(id)); }; return <><button onClick={first} /><button onClick={second} /></>;")), errors: [{ messageId: "useQuery", data: { read: "getRows" } }, { messageId: "useQuery", data: { read: "getRow" } }] },
  ],
});

ruleTester({ lang: "tsx" }).run("no-server-data-in-effect with the shared trace", effectRule, {
  valid: [
    accepted("an effect that only calls a prop", `function Panel({ onReady, id }) { const [row, setRow] = useState(null); useEffect(() => { onReady(); }, [onReady]); const show = async () => { setRow(await getRow(id)); }; return <button onClick={show}>{row}</button>; }`),
  ],
  invalid: [
    ...ODD_KEYS.map((key) => reported(`a key named ${key}`, component(`useEffect(() => { getRows(reads["${key}"]).then(setRows); }, []);`))),
    reported("functions that each run the one before twice", component(`${chain("getRows(id)")} useEffect(() => { step25().then(setRows); }, []);`)),
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-server-data-in-handler"])).resolves.toBeGreaterThan(0);
});
