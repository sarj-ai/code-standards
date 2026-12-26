import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

import { afterAll, expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-server-data-in-effect.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

const root = mkdtempSync(join(tmpdir(), "server-data-in-effect-"));
for (const [name, dependencies] of Object.entries({ plain: { react: "19.0.0" }, query: { "@tanstack/react-query": "5.0.0" }, swr: { swr: "2.0.0" } })) {
  mkdirSync(join(root, name));
  writeFileSync(join(root, name, "package.json"), JSON.stringify({ dependencies }));
}
afterAll(() => { rmSync(root, { recursive: true }); });

const IMPORTS = `import React, { startTransition, useCallback, useEffect, useEffectEvent, useLayoutEffect, useReducer, useRef, useState, useTransition } from "react";
import { getRow, getRows, listRows, saveRow, voiceFetch } from "./actions";
import * as api from "@/lib/api";
import { loadImage } from "@/lib/pictures";
import { readDraft } from "@/lib/draft-storage";
import { getToken } from "@/lib/auth/client";
import { getThing } from "some-package";
`;
const file = (code: string, folder = "query", name = "view.tsx") => ({ code: IMPORTS + code, filename: join(root, folder, name) });
const hook = (body: string, outside = "") => `${outside}
function useRows({ id, onReadRows, onRows, file, clip }: Props) {
  const [rows, setRows] = useState([]);
  const [failed, setFailed] = useState(false);
  const [state, dispatch] = useReducer(reducer, null);
  const ref = useRef(null);
  ${body}
}`;
const effect = (body: string, outside = "") => hook(`useEffect(() => { ${body} }, [id]);`, outside);
const view = (props: string, read: string, outside = "") => `${outside}
function View(${props}) { const [rows, setRows] = useState([]); useEffect(() => { ${read}.then(setRows); }, []); }`;
const accepted = (name: string, code: string, folder?: string, path?: string) => ({ name, ...file(code, folder, path) });
const reported = (name: string, code: string, read = "getRows", folder?: string) => ({ name, ...file(code, folder), errors: [{ messageId: "useQuery", data: { read } }] });
const LOAD = "const load = async () => { setRows(await getRows(id)); }; load();";

ruleTester({ lang: "tsx" }).run("no-server-data-in-effect", rule, {
  valid: [
    accepted("a poll that hands itself to then", effect("const poll = () => getRows(id).then(poll); void poll();")),
    accepted("a callback that wraps itself", hook("const load = useCallback(load, []); useEffect(() => { void load(); }, []);")),
    accepted("two callbacks that wrap each other", hook("const load = useCallback(again, []); const again = useCallback(load, []); useEffect(() => { void load(); }, []);")),
    accepted("two functions that hand each other to then", effect("void first();", "const first = () => getRow(1).then(second); const second = () => getRow(2).then(first);")),
    accepted("a package without a query library", effect(LOAD), "plain"),
    accepted("a test file", effect(LOAD), "query", "view.test.tsx"),
    accepted("a story", effect(LOAD), "query", "view.stories.tsx"),
    { name: "a generated file", ...file(effect(LOAD)), code: `// @generated\n${IMPORTS}${effect(LOAD)}` },
    accepted("a read outside an effect", hook("const load = async () => { setRows(await getRows(id)); }; return load;")),
    accepted("an effect hook of its own", hook(`useOther(() => { ${LOAD} });`)),
    accepted("nothing stored", effect("const load = async () => { const rows = await getRows(id); console.log(rows); }; load();")),
    accepted("only a flag stored", effect("const load = async () => { await getRows(id); setFailed(false); }; load();")),
    accepted("a constant stored after a test of the answer", effect("const load = async () => { const rows = await getRows(id); if (rows.length === 0) setFailed(true); }; load();")),
    accepted("the error stored", effect("getRows(id).catch((error) => { setFailed(error); });")),
    accepted("the second callback of then", effect("getRows(id).then(undefined, (error) => { setFailed(error); });")),
    accepted("a property with the name of the answer", effect("const load = async () => { const failed = await getRows(id); console.log(failed); setRows(props.failed); }; load();")),
    accepted("a ref", effect("const load = async () => { ref.current = await getRows(id); }; load();")),
    accepted("a prop callback", effect("const load = async () => { onRows(await getRows(id)); }; load();")),
    accepted("a router refresh after polling", effect("const timer = setInterval(async () => { const rows = await getRows(id); if (rows.done) router.refresh(); }, 500);")),
    accepted("a read that is not awaited", effect("setRows(getRows(id));")),
    accepted("a sync read passed to an awaited write", effect("const save = async () => { const saved = await saveRow(getRow(id)); setRows(saved); }; save();")),
    accepted("a sync read behind a local function", effect("const pick = () => getRows(id); setRows(pick());")),
    accepted("a write", effect("const save = async () => { setRows(await saveRow(id)); }; save();")),
    accepted("a POST", effect("const save = async () => { setRows(await voiceFetch(id, { method: 'POST' })); }; save();")),
    accepted("a lazy module", effect("import('./chart').then((chart) => { setRows(chart); });")),
    accepted("a read from a package", effect("const load = async () => { setRows(await getThing(id)); }; load();")),
    accepted("a read from the result of a hook", hook("const client = useClient(); useEffect(() => { client.getRows(id).then(setRows); }, [id]);")),
    accepted("a browser global", effect("const load = async () => { setRows(await navigator.mediaDevices.getUserMedia({ audio: true })); }; load();")),
    accepted("a method of a local object", effect("const load = async () => { setRows(await popup.load()); }; load();", "const popup = createPopup();")),
    accepted("an image", effect("const load = async () => { setRows(await loadImage(id)); }; load();")),
    accepted("browser storage", effect("const load = async () => { setRows(await readDraft(id)); }; load();")),
    accepted("a sign-in token", effect("const load = async () => { setRows(await getToken()); }; load();")),
    accepted("a file by its name", effect("const load = async () => { setRows(await getRows(file)); }; load();")),
    accepted("a file in an object", effect("const load = async () => { setRows(await getRows({ audio: file })); }; load();")),
    accepted("a file by its type", effect("const load = async (chosen: File) => { setRows(await getRows(chosen)); }; load(clip);")),
    accepted("a file from state", hook("const [chosen, setChosen] = useState<File | null>(null); useEffect(() => { getRows(chosen).then(setRows); }, [chosen]);")),
    accepted("an event listener", effect("const load = async () => { setRows(await getRows(id)); }; window.addEventListener('focus', () => { load(); });")),
    accepted("a subscription", effect("return room.on('rows', async () => { setRows(await getRows(id)); });")),
    accepted("a delayed search", effect("const timer = setTimeout(async () => { setRows(await getRows(id)); }, 300);")),
    accepted("the cleanup", effect("return () => { getRows(id).then(setRows); };")),
    accepted("fetch in the effect", effect("const load = async () => { const response = await fetch('/api/rows'); setRows(await response.json()); }; load();")),
    accepted("fetch for analytics", effect("send().then(setRows);", "async function send() { const response = await fetch('/api/telemetry'); return response.json(); }")),
    accepted("a triplet reported by its own rule", `function View({ id }) { const [rows, setRows] = useState([]); const [loading, setLoading] = useState(true); const [error, setError] = useState(null); useEffect(() => { getRows(id).then((found) => { setRows(found); setLoading(false); }).catch(setError); }, [id]); }`),
    accepted("an object key with the name of the answer", effect("const load = async () => { const found = await getRows(id); console.log(found); setRows({ found: true }); }; load();")),
    accepted("a method of a listed item", effect("id.forEach((item) => { item.getRows().then(setRows); });")),
    accepted("a stored function that uses the answer later", effect("const load = async () => { const found = await getRows(id); setRows({ save: () => saveRow(found) }); }; load();")),
    accepted("a file typed in the props", view("{ picked }: { readonly picked: File }", "getRows(picked)")),
    accepted("a file typed by an interface", view("{ picked }: Props", "getRows(picked)", "interface Props { id: string; picked?: File }")),
    accepted("a file typed by an exported alias", view("{ picked }: Readonly<Props>", "getRows(picked)", "export type Props = { picked: File | null; id: string };")),
    accepted("a file of the props object", view("props: { readonly picked: File }", "getRows(props.picked)")),
    accepted("a file by its member name", view("props", "getRows(props.file)")),
    accepted("each of the files", view("{ picked }: { picked: readonly File[] }", "Promise.all(picked.map(async (item) => getRows(item)))")),
    accepted("a bare load of a prop member", view("{ source }", "source.load()")),
    accepted("a bare load prop", view("{ load }", "load()")),
    ...["getOrCreateRow", "findOrCreate", "getAndLockRow", "getRowOrCreate"].map((read) => accepted(`a write named ${read}`, view("{ id }", `api.${read}(id)`))),
    ...["listMicrophones", "getAudioInputs", "queryPermission", "getPosition", "listDevices", "getSession", "findElement"].map((read) => accepted(`a browser read named ${read}`, view("{ id }", `api.${read}(id)`))),
    ...["offline-drafts", "chrome-settings", "capacitor", "geolocation", "local-db"].map((path) => accepted(`a browser module named ${path}`, view("{ id }", "getThat(id)", `import { getThat } from "@/lib/${path}";`))),
    accepted("a write fed by a read", effect("const move = async () => { const found = await getRows(id); setRows(await saveRow(found)); }; move();")),
    accepted("a write around a read", effect("const move = async () => { const saved = await saveRow(await getRows(id)); setRows(saved); }; move();")),
    accepted("a write for each answer", effect("const move = async () => { const found = await getRows(id); setRows(await Promise.all(found.map((row) => saveRow(row)))); }; move();")),
    accepted("a write in a chain", effect("getRows(id).then((found) => saveRow(found)).then(setRows);")),
    accepted("a sync read in a variable", effect("const found = getRows(id); setRows(found);")),
    accepted("a variable that names itself", effect("const again = again; again.getRows(id).then(setRows);")),
    accepted("a setter from elsewhere", effect("getRows(id).then((found) => { setAll(found); });")),
    accepted("a name that only starts like a read", effect("const run = async () => { setRows(await api.listen(id)); setRows(await api.getaway(id)); }; run();")),
    accepted("useQuery", hook("const query = useQuery({ queryKey: [id], queryFn: () => getRows(id) }); useEffect(() => { setFailed(query.isError); }, [query]);")),
  ],
  invalid: [
    reported("a server action", effect(LOAD)),
    reported("a package with swr", effect(LOAD), "getRows", "swr"),
    reported("useLayoutEffect", hook(`useLayoutEffect(() => { ${LOAD} }, [id]);`)),
    reported("React.useEffect", hook(`React.useEffect(() => { ${LOAD} }, [id]);`)),
    reported("a guard", effect("let current = true; const load = async () => { const found = await getRows(id); if (!current) return; setRows(found); }; load(); return () => { current = false; };")),
    reported("then with the setter", effect("getRows(id).then(setRows);")),
    reported("then with a callback", effect("getRows(id).then((found) => { setRows(found); });")),
    reported("a chain of then", effect("getRows(id).then((found) => found.items).then((items) => { setRows(items); });")),
    reported("destructuring", effect("const load = async () => { const { items: [first], ...rest } = await getRows(id); setRows(rest); }; load();")),
    reported("a derived constant", effect("const load = async () => { const found = await getRows(id); const names = found.map((row) => row.name); setRows({ names }); }; load();")),
    reported("a value assigned later", effect("const load = async () => { let found = null; try { found = await getRows(id); } catch {} setRows(found); }; load();")),
    reported("a state updater", effect("const load = async () => { const found = await getRows(id); setRows((rows) => { return [...rows, ...found]; }); }; load();")),
    reported("an updater that fills a map", effect("const load = async () => { const found = await getRows(id); setRows((rows) => { const next = new Map(rows); for (const row of found) next.set(row.id, row); return next; }); }; load();")),
    reported("a row replaced in an updater", effect("const load = async () => { const fresh = await getRow(id); setRows((rows) => rows.map((row) => row.id === id ? fresh : row)); }; load();"), "getRow"),
    reported("each row stored", effect("const load = async () => { const found = await getRows(id); found.forEach((row) => { setRows(row); }); }; load();")),
    reported("dispatch", effect("const load = async () => { dispatch({ type: 'loaded', rows: await getRows(id) }); }; load();")),
    reported("Promise.all", effect("const load = async () => { const [saved, found] = await Promise.all([saveRow(id), listRows(id)]); setRows(found); }; load();"), "listRows"),
    reported("one read for each item", effect("const load = async () => { setRows(await Promise.all(id.map((one) => getRow(one)))); }; load();"), "getRow"),
    reported("one async read for each item", effect("const load = async () => { setRows(await Promise.all(id.map(async (one) => { const row = await getRow(one); return row; }))); }; load();"), "getRow"),
    reported("a read behind a condition", effect("const load = async () => { setRows(await (id === null ? null : getRows(id))); }; load();")),
    reported("a read behind a cached value", effect("const load = async () => { setRows(await (cached.current ?? getRows(id))); }; load();")),
    reported("the client helpers of a module", effect("api.rows.list(id).then(setRows);"), "list"),
    reported("a read as a prop", effect("const load = async () => { setRows(await onReadRows(id)); }; load();"), "onReadRows"),
    reported("a read of the props object", "function View(props) { const [rows, setRows] = useState([]); useEffect(() => { props.loadRows(props.id).then(setRows); }, [props]); }", "loadRows"),
    reported("a read taken from the props object", "function View(props) { const { loadRows } = props; const [rows, setRows] = useState([]); useEffect(() => { loadRows(props.id).then(setRows); }, [loadRows, props]); }", "loadRows"),
    reported("a fetch wrapper", effect("const load = async () => { const response = await voiceFetch(id, { signal }); setRows(Rows.parse(await response.json())); }; load();"), "voiceFetch"),
    reported("a fetch in the same file", effect("loadIt(id).then(setRows);", "async function loadIt(id) { const response = await fetch(`/api/rows/${id}`); return response.json(); }"), "fetch"),
    reported("a read behind a function of the file", effect("const load = async () => { setRows(await settle(id)); }; load();", "async function settle(id) { try { return toState(await getRows(id)); } catch { return null; } }")),
    reported("a read that a function of the file hands on", effect("settle(id).then(setRows);", "const settle = (id) => getRows(id);")),
    reported("a loader of the component", hook("const load = useCallback(async () => { setRows(await getRows(id)); }, [id]); useEffect(() => { load(); }, [load]);")),
    reported("the loader passed as the effect", hook("const load = () => { getRows(id).then(setRows); }; useEffect(load, [id]);")),
    reported("a receiver of the component", hook("const receive = useEffectEvent((found) => { const view = toView(found); setRows(view); }); useEffect(() => { getRows(id).then((found) => { receive(found.data); }); }, [id]);")),
    reported("a function called at once", effect("(async () => { setRows(await getRows(id)); })();")),
    reported("startTransition", effect("startTransition(async () => { setRows(await getRows(id)); });")),
    reported("the starter of useTransition", hook("const [pending, begin] = useTransition(); useEffect(() => { begin(async () => { setRows(await getRows(id)); }); }, [id]);")),
    reported("polling", effect("const timer = setInterval(async () => { setRows(await getRows(id)); }, 500); return () => { clearInterval(timer); };")),
    reported("polling through window", effect("const load = async () => { setRows(await getRows(id)); }; const timer = window.setInterval(load, 500);")),
    reported("a pending promise", effect("const pending = getRows(id); pending.then(setRows);")),
    reported("a pending promise that is awaited", effect("const load = async () => { const pending = getRows(id); setRows(await pending); }; load();")),
    reported("a poll that starts itself again", effect("const poll = () => getRows(id).then((found) => { setRows(found); }).then(poll); void poll();")),
    reported("a promise inside the answer", effect("const load = async () => { const found = await getRows(id); setRows(await found.items); }; load();")),
    reported("a helper of the file around the answer", effect("const load = async () => { const found = await getRows(id); setRows(toView(found)); }; load();", "function toView(found) { return found.items; }")),
    reported("an id beside a file in the props", view("{ id, picked }: { id: string; picked: File }", "getRows(id)")),
    reported("an id of a props object with a file", view("props: { id: string; picked: File }", "getRows(props.id)")),
    reported("two things read at once", view("{ id }", "api.getNameAndRows(id)"), "getNameAndRows"),
    reported("a load of a module", view("{ id }", "api.load(id)"), "load"),
    reported("two stored answers, one report", effect("getRows(id).then(setRows); getRow(id).then(setRows);")),
    { name: "two effects", ...file(hook("useEffect(() => { getRows(id).then(setRows); }, [id]); useEffect(() => { getRow(id).then(setRows); }, [id]);")), errors: [{ messageId: "useQuery" }, { messageId: "useQuery" }] },
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-server-data-in-effect"])).resolves.toBeGreaterThan(0);
});
