import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

import { afterAll, expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-stale-effect-answer.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

const root = mkdtempSync(join(tmpdir(), "stale-effect-answer-"));
for (const [name, dependencies] of Object.entries({ plain: { react: "19.0.0" }, query: { "@tanstack/react-query": "5.0.0" } })) {
  mkdirSync(join(root, name));
  writeFileSync(join(root, name, "package.json"), JSON.stringify({ dependencies }));
}
afterAll(() => { rmSync(root, { recursive: true }); });

const IMPORTS = `import React, { startTransition, useCallback, useEffect, useEffectEvent, useLayoutEffect, useMemo, useReducer, useRef, useState, useTransition } from "react";
import { useParams, useSearchParams } from "next/navigation";
import { applyRow, build, debounce, isCurrent, send } from "./api";
import { useMounted, useStore, useTranslations } from "@/lib/hooks";
import { useSession } from "some-package";
`;
const file = (code: string, name = "view.tsx", folder = "plain") => ({ code: IMPORTS + code, filename: join(root, folder, name) });
const hook = (body: string, outside = "") => `${outside}
function useRows({ open, params, ...rest }) {
  const [id, setId] = useState("a");
  const [rows, setRows] = useState([]);
  const [failed, setFailed] = useState(false);
  const [key, setKey] = useState("");
  const [state, dispatch] = useReducer(reducer, null);
  const ref = useRef(0);
  const flag = useRef(true);
  ${body}
  return { rows, setId, setKey, dispatch };
}`;
const effect = (body: string, outside = "") => hook(`useEffect(() => { ${body} }, [id]);`, outside);
const loader = (rest: string) => effect(`const load = async () => { const found = await send(id); ${rest} }; load();`);
const view = (outside: string) => `function View({ id }) { const [rows, setRows] = useState([]); useEffect(() => { send(id).then(setRows); }, [id]); return <p>{rows}</p>; }\n${outside}`;
const page = (element: string) => view(`export function Page() { const [id, setId] = useState(""); return ${element}; }`);
const accepted = (name: string, code: string, path?: string, folder?: string) => ({ name, ...file(code, path, folder) });
const reported = (name: string, code: string, read = "send", key = "id", path?: string, folder?: string) => ({ name, ...file(code, path, folder), errors: [{ messageId: "dropOldAnswer", data: { read, key } }] });
const failed = (name: string, code: string) => ({ ...reported(name, code), errors: [{ messageId: "dropOldFailure", data: { read: "send", key: "id" } }] });
const polled = (name: string, code: string) => ({ ...reported(name, code), errors: [{ messageId: "rememberKey", data: { read: "send", key: "id" } }] });
const shared = (name: string, code: string) => ({ ...reported(name, code), errors: [{ messageId: "numberRequests", data: { read: "send", key: "id" } }] });

const GUARD = "let current = true;";
const CLEANUP = "return () => { current = false; };";

ruleTester({ lang: "tsx" }).run("no-stale-effect-answer", rule, {
  valid: [
    accepted("a page added to the list", effect("send(id).then((found) => { setRows((shown) => [...shown, ...found]); });")),
    accepted("a page joined with concat", effect("send(id).then((found) => { setRows((shown) => shown.rows.concat(found)); });")),
    accepted("a page merged by a helper", effect("send(id).then((found) => { setRows((shown) => build(shown, found)); });")),
    accepted("a page merged in a map", effect("send(id).then((found) => { setRows((shown) => { const all = new Map(shown); found.forEach((row) => { all.set(row.id, row); }); return all; }); });")),
    accepted("a request number beside the answer", effect("const run = ++ref.current; dispatch({ type: 'start', run }); send(id).then((found) => { dispatch({ type: 'done', run, found }); });")),
    accepted("a random id beside the answer", effect("const run = crypto.randomUUID(); send(id).then((found) => { dispatch({ type: 'done', run, found }); });")),
    accepted("a token beside the answer", effect("const token = {}; send(id).then((found) => { dispatch({ type: 'done', token, found }); });")),
    accepted("throwIfAborted", effect("const controller = new AbortController(); const load = async () => { const found = await send(id); controller.signal.throwIfAborted(); setRows(found); }; load().catch(build); return () => { controller.abort(); };")),
    ...["applyRow", "build.saveDraft", "build.patch", "build.post", "build.updateRow", "createRow", "deleteRow", "setRow", "sendRow"].map((name) => accepted(`a write with ${name}`, effect(`${name}(id).then(setRows);`))),
    accepted("a posted write", effect("const load = async () => { const answer = await fetch('/api/rows', { method: 'POST', body: id }); setRows(await answer.json()); }; load();")),
    accepted("a gate that gets the answer and the latest key", loader("const next = settle(id, ref.current, found); setFailed(next); if (!isCurrent(id, ref.current)) return; await build(); setRows(found);").replace("const load", "ref.current = id; const load")),
    accepted("a key in a state of its own", loader("setRows(found); setKey(id);").replace("return { rows, setId, setKey, dispatch };", "return { rows: key === id ? rows : [], setId, setKey, dispatch };")),
    accepted("a wrapper with the key", page("<div key={id}><View id={id} onPick={setId} /></div>")),
    accepted("a signal in named options", effect("const controller = new AbortController(); const options = { signal: controller.signal }; send(id, options).then(setRows); return () => { controller.abort(); };")),
    accepted("a whole controller", effect("const controller = new AbortController(); send(id, controller).then(setRows); return () => { controller.abort(); };")),
    ...["@/app/actions/rows", "./actions", "./save-action", "../rowActions"].map((path) => accepted(`a Server Action of ${path}`, `import { readRows } from "${path}";` + effect("readRows(id).then(setRows);"))),
    accepted("a constant prop", page("<View id={LINK} onPick={setId} />") + "const LINK = build();"),
    accepted("a callback that also reads the key", effect("build().then((first) => { ref.current = id; send(first).then(setRows); });")),
    accepted("a flag in the stored value", loader("setRows(current ? found : []);").replace("const load", `${GUARD} const load`).replace("load(); }", `load(); ${CLEANUP} }`)),
    accepted("a flag around the receiver of another reader", effect(`${GUARD} const read = async () => { const found = await send(id); return found; }; const receive = (found) => { setRows(found); }; read().then((found) => { if (current) receive(found); }); ${CLEANUP}`)),
    accepted("a flag around a receiver that calls itself", effect(`${GUARD} const read = async () => { const found = await send(id); return found; }; const receive = (found) => { setRows(found); if (found.next) receive(found.next); }; read().then((found) => { if (current) receive(found); }); ${CLEANUP}`)),
    accepted("the latest key in a variable of the module", effect("latest = id; send(id).then((found) => { if (latest === id) setRows(found); });", "let latest = '';")),
    accepted("the latest key in an object of the module", effect("latest.id = id; send(id).then((found) => { if (latest.id === id) setRows(found); });", "const latest = { id: '' };")),
    accepted("a prop that another file gives", "function View({ id }) { const [rows, setRows] = useState([]); useEffect(() => { send(id).then(setRows); }, [id]); }"),
    accepted("a prop that is always the same", view("export const Page = () => <View id='a' />;")),
    accepted("a prop that is always the same in braces", view("export const Page = () => <View id={'a'} />;")),
    accepted("another component with the prop", page("<Other id={id} onPick={setId} />")),
    accepted("another prop of the component", page("<View onPick={setId} other={id} />")),
    accepted("a value of a project hook", hook("const { user } = useStore(); useEffect(() => { send(user).then(setRows); }, [user]);")),
    accepted("state that is set once on mount", `function View() { const [id, setId] = useState(""); const [rows, setRows] = useState([]); useEffect(() => { setId(build()); }, []); useEffect(() => { send(id).then(setRows); }, [id]); }`),
    accepted("state that only the answer sets", `function View() { const [page, setPage] = useState(1); const [rows, setRows] = useState([]); useEffect(() => { send(page).then((found) => { setRows(found); setPage(found.page); }); }, [page]); }`),
    accepted("state that nobody sets", `function View() { const [id, setId] = useState(""); const [rows, setRows] = useState([]); useEffect(() => { send(id).then(setRows); }, [id, setId]); }`),
    accepted("state without a setter", `function View() { const [id] = useState(""); const [rows, setRows] = useState([]); useEffect(() => { send(id).then(setRows); }, [id]); }`),
    accepted("a busy state that stops the effect", `function View() { const [id, setId] = useState(""); const [busy, setBusy] = useState(false); const [rows, setRows] = useState([]); useEffect(() => { if (busy) return; const load = async () => { setBusy(true); setRows(await send(id)); setBusy(false); }; load(); }, [busy, id]); return <button onClick={() => { setId(build()); }} />; }`),
    accepted("no dependencies", hook("useEffect(() => { send(id).then(setRows); }, []);")),
    accepted("no dependency array", hook("useEffect(() => { send(id).then(setRows); });")),
    accepted("a setter and a ref", hook("useEffect(() => { send(ref.current, setId).then(setRows); }, [ref, setId]);")),
    accepted("a constant of the module", hook("useEffect(() => { send(LIMIT).then(setRows); }, [LIMIT]);", "const LIMIT = build(5);")),
    accepted("state without a setter", hook("const [session] = useState(build); useEffect(() => { send(session).then(setRows); }, [session]);")),
    accepted("a route parameter", hook("const { slug } = useParams(); useEffect(() => { send(slug).then(setRows); }, [slug]);")),
    accepted("a translator of the project", hook("const words = useTranslations(); useEffect(() => { send(words).then(setRows); }, [words]);")),
    accepted("a hook of a package", hook("const session = useSession(); useEffect(() => { send(session).then(setRows); }, [session]);")),
    accepted("a value that only opens the gate", hook("useEffect(() => { if (open) send(ref.current).then(setRows); }, [open]);")),
    accepted("a value that isn't a dependency", hook("useEffect(() => { send(id).then(setRows); }, [open]);")),
    accepted("an effect that sends once", effect("if (flag.current) return; flag.current = true; send(id).then(setRows);")),
    accepted("another useEffect", "import { useEffect as own } from './own';" + hook("own(() => { send(id).then(setRows); }, [id]);")),
    accepted("a variable without a value", effect("let query; send(query).then(setRows);")),
    accepted("a function that calls itself", effect("const again = (value) => again(value); send(again(1)).then(setRows);")),
    accepted("an argument that is left out", hook("const load = async (value = ref.current) => { setRows(await send(value)); }; useEffect(() => { load(); }, [id]);")),
    accepted("a list that is only read with the key", effect("const ids = [build()]; ids.includes(id); send(ids).then(setRows);")),
    accepted("an ignored answer", effect("send(id).then(() => { setRows([]); });")),
    accepted("a constant after a write", effect("const save = async () => { await send(id); setFailed(false); }; save();")),
    accepted("a call that isn't awaited", effect("setRows(build(id));")),
    accepted("a prop as the receiver", effect("send(id).then(rest.onRows);")),
    accepted("a flag", effect(`${GUARD} send(id).then((found) => { if (current) setRows(found); }); ${CLEANUP}`)),
    accepted("a flag with an early return", effect(`${GUARD} const load = async () => { const found = await send(id); if (!current) return; setRows(found); }; load(); ${CLEANUP}`)),
    accepted("a flag in an else branch", effect(`let old = false; send(id).then((found) => { if (old) return; else setRows(found); }); return () => { old = true; };`)),
    accepted("a flag with an operator", effect(`${GUARD} send(id).then((found) => current && setRows(found)); ${CLEANUP}`)),
    accepted("a flag in a ternary", effect(`${GUARD} send(id).then((found) => { setRows(current ? found : []); }); ${CLEANUP}`)),
    accepted("a flag in a switch", effect(`${GUARD} send(id).then((found) => { switch (found.kind) { case "a": if (!current) break; setRows(found); } }); ${CLEANUP}`)),
    accepted("a flag in an object", effect("const run = { alive: true }; send(id).then((found) => { if (run.alive) setRows(found); }); return () => { run.alive = false; };")),
    accepted("a flag kept in a constant", effect(`${GUARD} const load = async () => { const found = await send(id); const old = !current; if (old) return; setRows(found); }; load(); ${CLEANUP}`)),
    accepted("a flag read by a helper", effect(`${GUARD} const isOld = () => !current; send(id).then((found) => { if (!isOld()) setRows(found); }); ${CLEANUP}`)),
    accepted("a flag around the receiver", effect(`${GUARD} const receive = (found) => { setRows(found); }; send(id).then((found) => { if (current) receive(found); }); ${CLEANUP}`)),
    accepted("a flag in an earlier step", effect(`${GUARD} send(id).then((found) => { if (!current) throw new Error("old"); return found; }).then(setRows); ${CLEANUP}`)),
    accepted("a flag in the reader", effect(`${GUARD} const read = async () => { const found = await send(id); return current ? found : null; }; read().then((found) => { if (found) setRows(found); }); ${CLEANUP}`)),
    accepted("a flag in a chained reader", effect(`${GUARD} const read = async () => { const found = await send(id); if (!current) throw new Error("old"); return found; }; read().then(setRows); ${CLEANUP}`)),
    accepted("a flag passed as a function", hook("const load = async (value, isOld) => { const found = await send(value); if (!isOld()) setRows(found); }; useEffect(() => { let old = false; load(id, () => old); return () => { old = true; }; }, [id]);")),
    accepted("a flag passed in an object", hook("const load = async (value, run) => { const found = await send(value); if (!run.old) setRows(found); }; useEffect(() => { const run = { old: false }; load(id, run); return () => { run.old = true; }; }, [id]);")),
    accepted("a branch that awaits and returns", loader("if (mine !== ref.current) return; if (!found) { await send(1); return; } setRows(found);").replace("const load", "ref.current += 1; const mine = ref.current; const load")),
    accepted("a request number", effect("const mine = ++ref.current; send(id).then((found) => { if (mine === ref.current) setRows(found); });")),
    accepted("the latest key in a ref", effect("ref.current = id; send(id).then((found) => { if (ref.current === id) setRows(found); });")),
    accepted("a ref that the cleanup clears for good", effect("send(id).then((found) => { if (flag.current) setRows(found); }); return () => { flag.current = false; };")),
    accepted("a mounted ref of another file", hook("const mounted = useMounted(); useEffect(() => { send(id).then((found) => { if (mounted.current) setRows(found); }); }, [id]);")),
    accepted("a check of another file", effect("send(id).then((found) => { if (isCurrent()) setRows(found); });")),
    accepted("a check of another file with a key", effect("send(id).then((found) => { if (isCurrent(found, id)) setRows(found); });")),
    accepted("an aborted signal", effect("const controller = new AbortController(); send(id).then((found) => { if (!controller.signal.aborted) setRows(found); }); return () => { controller.abort(); };")),
    accepted("a call that is aborted", effect("const controller = new AbortController(); send(id, { signal: controller.signal }).then(setRows); return () => { controller.abort(); };")),
    accepted("a joined signal", effect("const left = new AbortController(); send(id, AbortSignal.any([left.signal])).then(setRows); return () => { left.abort(); };")),
    accepted("a comparison with an object", effect("send(id).then((found) => { if (Object.is(ref.current, id)) setRows(found); }); ref.current = id;")),
    accepted("a flag in a list", effect(`${GUARD} send(id).then((found) => { if ([current].includes(true)) setRows(found); }); ${CLEANUP}`)),
    accepted("a part of what another file says", effect("send(id).then((found) => { if (isCurrent().yes) setRows(found); });")),
    accepted("a prop that checks", hook("useEffect(() => { send(id).then((found) => { if (open()) setRows(found); }); }, [id]);")),
    accepted("a ref that another effect keeps up to date", hook("useEffect(() => { ref.current = id; }); useEffect(() => { send(id).then((found) => { if (ref.current === id) setRows(found); }); }, [id]);")),
    accepted("a receiver that also clears the rows", effect(`${GUARD} const receive = (found) => { setRows(found); }; receive([]); send(id).then((found) => { if (current) receive(found); }); ${CLEANUP}`)),
    accepted("a flag around a function that stores the answer", loader("const put = () => { setRows(found); }; if (current) put();").replace("const load", `${GUARD} const load`).replace("load(); }", `load(); ${CLEANUP} }`)),
    accepted("a flag in the step before a callback", effect(`${GUARD} send(id).then((found) => { if (!current) throw new Error("old"); return found; }).then((found) => { setRows(found); }); ${CLEANUP}`)),
    accepted("a flag two steps earlier", effect(`${GUARD} send(id).then((found) => { if (!current) throw new Error("old"); return found; }).then((found) => found.rows).then(setRows); ${CLEANUP}`)),
    accepted("a receiver that another job also calls", effect(`${GUARD} const receive = (found) => { setRows(found); }; const clear = async () => { await build(); receive([]); }; clear(); send(id).then((found) => { if (current) receive(found); }); ${CLEANUP}`)),
    accepted("an await in a function between the check and the setter", effect(`${GUARD} send(id).then((found) => { if (!current) return; const later = async () => { await build(); }; later(); setRows(found); }); ${CLEANUP}`)),
    accepted("an await after the setter", effect(`${GUARD} const load = async () => { const found = await send(id); if (!current) return; setRows(found); await build(); }; load(); ${CLEANUP}`)),
    accepted("the key beside the answer", effect("send(id).then((found) => { setRows({ id, found }); });")),
    accepted("the key beside the answer in a constant", loader("const next = { id, found }; setRows(next);")),
    accepted("an action with the key", effect("send(id).then((found) => { dispatch({ type: 'loaded', id, found }); });")),
    accepted("a cache by key", effect("send(id).then((found) => { setRows((cached) => ({ ...cached, [id]: found })); });")),
    accepted("a map by key", effect("send(id).then((found) => { setRows((cached) => new Map(cached).set(id, found)); });")),
    accepted("entries added to a cache", effect("send(id).then((found) => { setRows((cached) => ({ ...cached, ...found })); });")),
    accepted("an updater that compares the key", effect("send(id).then((found) => { setRows((shown) => shown.id === id ? { ...shown, found } : shown); });")),
    accepted("the key compared while rendering", hook("useEffect(() => { send(id).then(setRows); }, [id]); const shown = rows?.id === id ? rows : null;")),
    accepted("the key looked up while rendering", hook("useEffect(() => { send(id).then(setRows); }, [id]); const shown = rows[id];")),
    accepted("a component rendered with a key", page("<View id={id} key={id} onPick={setId} />")),
    accepted("an updater that keeps the newer version", effect("send(id).then((found) => { setRows((shown) => shown.version > found.version ? shown : found); });")),
    accepted("the key ruled out while rendering", hook("useEffect(() => { send(id).then(setRows); }, [id]); if (rows.id !== id) return null;")),
    accepted("the key on the left while rendering", hook("useEffect(() => { send(id).then(setRows); }, [id]); const shown = id === rows.id ? rows : null;")),
    accepted("a guarded failure", effect(`${GUARD} send(id).then((found) => { if (current) setRows(found); }).catch(() => { if (current) setFailed(true); }); ${CLEANUP}`)),
    accepted("a guarded catch clause", effect(`${GUARD} const load = async () => { try { const found = await send(id); if (current) setRows(found); } catch { if (current) setFailed(true); } }; load(); ${CLEANUP}`)),
    accepted("a guarded helper in a catch", hook(`const fail = () => { setFailed(true); }; useEffect(() => { ${GUARD} send(id).then((found) => { if (current) setRows(found); }).catch(() => { if (current) fail(); }); ${CLEANUP} }, [id]);`)),
    accepted("a failure that ends a spinner", effect(`${GUARD} send(id).then((found) => { if (current) setRows(found); }).catch(() => { setFailed(false); }); ${CLEANUP}`)),
    accepted("an abort that is told apart", effect("const controller = new AbortController(); send(id, controller.signal).then(setRows).catch((error) => { if (error.name === 'AbortError') return; setFailed(true); }); return () => { controller.abort(); };")),
    accepted("a failure that is swallowed first", effect(`${GUARD} send(id).then((found) => { if (current) setRows(found); }).catch(() => null).catch(() => { setFailed(true); }); ${CLEANUP}`)),
    accepted("a failure with its key", effect(`${GUARD} send(id).then((found) => { if (current) setRows(found); }).catch(() => { setFailed({ id }); }); ${CLEANUP}`)),
    accepted("a failure compared with the key", hook(`useEffect(() => { ${GUARD} send(id).then((found) => { if (current) setRows(found); }).catch(() => { setFailed(ref); }); ${CLEANUP} }, [id]); const shown = failed.id === id;`)),
    accepted("an error that is told apart by its class", effect("const controller = new AbortController(); send(id, controller.signal).then(setRows).catch((error) => { if (error instanceof DOMException) return; setFailed(true); }); return () => { controller.abort(); };")),
    accepted("a failure that another file handles first", effect(`${GUARD} send(id).then((found) => { if (current) setRows(found); }).catch(build).catch(() => { setFailed(true); }); ${CLEANUP}`)),
    accepted("a failure of an earlier call", effect(`${GUARD} const load = async () => { try { build(); } catch { setFailed(true); const found = await send(id); if (current) setRows(found); } }; load(); ${CLEANUP}`)),
    accepted("a poll that starts itself again", effect(`${GUARD} const poll = () => send(id).then((found) => { if (current) setRows(found); }).then(poll); poll(); ${CLEANUP}`)),
    accepted("an effect that no-server-data-in-effect reports", effect("fetchRows(id).then(setRows);").replace("function useRows", "import { fetchRows } from './rows';\nfunction useRows"), "view.tsx", "query"),
    accepted("a test", effect("send(id).then(setRows);"), "view.test.tsx"),
    accepted("a story", effect("send(id).then(setRows);"), "view.stories.tsx"),
  ],
  invalid: [
    reported("a posted query", effect("const load = async () => { const answer = await fetch('/api/search', { method: 'POST', body: id }); setRows(await answer.json()); }; load();"), "fetch"),
    reported("an updater that ignores what it gets", effect("send(id).then((found) => { setRows((shown) => found); });")),
    reported("a fixed word beside the answer", effect("const type = 'done'; send(id).then((found) => { dispatch({ type, found }); });")),
    reported("another part of the answer beside it", loader("const total = found.total; dispatch({ total, found });")),
    reported("a prop beside the answer", effect("send(id).then((found) => { dispatch({ open, found }); });")),
    polled("a loader that also runs in an interval", hook("const load = async () => { setRows(await send(id)); }; useEffect(() => { load(); const timer = setInterval(load, 500); return () => { clearInterval(timer); }; }, [id]); const again = () => { load(); };")),
    polled("a loader outside the effect that only an interval starts", hook("const load = async () => { setRows(await send(id)); }; useEffect(() => { const timer = setInterval(load, 500); return () => { clearInterval(timer); }; }, [id]);")),
    reported("a posted search of a client", effect("build.post('/api/search', { id }).then(setRows);"), "post"),
    reported("a time beside the answer", effect("const at = Date.now(); send(id).then((found) => { dispatch({ at, found }); });")),
    reported("a helper of a loader that only the effect starts", hook("const put = useCallback((found) => { setRows(found); }, []); const load = useCallback(async () => { put(await send(id)); }, [id, put]); useEffect(() => { load(); }, [load]);")),
    reported("a component with a key that is something else", page("<View id={id} key={LINK} onPick={setId} />")),
    shared("one loader of two effects", hook("const load = async () => { setRows(await send(id)); }; useEffect(() => { load(); }, [id]); useEffect(() => { load(); }, [id, key]);")),
    reported("a call beside a gate that doesn't get the answer", loader("settle(id, ref.current); setRows(found);").replace("const load", "ref.current = id; const load")),
    reported("a key in a state that nobody compares", loader("setRows(found); setKey(id);")),
    reported("a key stored by another function", hook("useEffect(() => { send(id).then(setRows); }, [id]); const pick = () => { setKey(id); }; const isSame = key === id;")),
    reported("a wrapper with another key", page("<div key={LINK}><View id={id} onPick={setId} /></div>")),
    ...["./transaction", "@/lib/reactions"].map((path) => reported(`a function of ${path}`, `import { readRows } from "${path}";` + effect("readRows(id).then(setRows);"), "readRows")),
    shared("a loader that a button starts", hook("const load = useCallback(async () => { setRows(await send(id)); }, [id]); useEffect(() => { load(); }, [load]); const again = () => { load(); };")),
    shared("a helper of a loader that the hook returns", hook("const put = (found) => { setRows(found); }; const load = async () => { put(await send(id)); }; useEffect(() => { load(); }, [id]); rest.onReady(load);")),
    reported("a reader that other code starts", hook("const read = async () => await send(id); useEffect(() => { read().then((found) => { setRows(found); }); }, [id]); rest.onReady(read);")),
    reported("a loader with a parameter", hook("const load = useCallback(async (value) => { setRows(await send(value)); }, []); useEffect(() => { load(id); }, [id, load]);")),
    reported("state that a memoized function sets", `function View() { const [id, setId] = useState(""); const [rows, setRows] = useState([]); const pick = useCallback(() => { setId(build()); }, []); useEffect(() => { send(id).then(setRows); }, [id]); return <button onClick={pick} />; }`),
    reported("an answer that is its own key", hook("useEffect(() => { send(rows.id).then(setRows); }, [rows]); const isEmpty = rows === null; const clear = () => { setRows([]); };"), "send", "rows"),
    reported("an answer read by a function of the file", loader("setRows(parse(await found.json()));").replace("function useRows", "const parse = (payload) => payload.rows;\nfunction useRows")),
    reported("a receiver that calls itself", effect("const receive = (found) => { setRows(found); if (found.next) receive(found.next); }; send(id).then((found) => { receive(found); });")),
    reported("a helper that tests the answer again", effect("const isGood = (list) => list.length > 0 || isGood(list.next); send(id).then((found) => { if (isGood(found)) setRows(found); });")),
    reported("a helper of the module that tests a number", effect("send(id).then((found) => { if (isLong(found, 5)) setRows(found); });", "const isLong = (list, limit) => limit > 0;")),
    reported("a check that stops nothing", loader("if (!current) build(); setRows(found);").replace("const load", `${GUARD} const load`).replace("load(); }", `load(); ${CLEANUP} }`)),
    reported("state of a layout effect", `function View() { const [id, setId] = useState(""); const [rows, setRows] = useState([]); useLayoutEffect(() => { send(id).then(setRows); }, [id]); return <input onChange={setId} />; }`),
    reported("state that another effect sets later", `function View({ first }) { const [id, setId] = useState(""); const [rows, setRows] = useState([]); useEffect(() => { setId(first); }, [first]); useEffect(() => { send(id).then(setRows); }, [id]); }`),
    reported("a state that is no busy flag", `function View() { const [id, setId] = useState(""); const [off, setOff] = useState(false); const [rows, setRows] = useState([]); useEffect(() => { if (off) return; setOff(false); send(id).then(setRows); }, [off, id]); return <button onClick={() => { setId(build()); setOff(true); }} />; }`),
    reported("search parameters of the page", hook("const query = useSearchParams(); useEffect(() => { send(query.get('id')).then(setRows); }, [query]);"), "send", "query"),
    reported("a prop that this file changes", page("<View id={id} onPick={setId} />")),
    reported("a derived prop that this file changes", page("<View id={id.trim()} onPick={setId} />")),
    reported("a prop of a component in a memo", page("<View id={id} onPick={setId} />").replace("function View({ id }) {", "const View = React.memo(({ id }) => {").replace("</p>; }", "</p>; });")),
    reported("a parameter of a hook that this file changes", `function useAnswer(value, id) { const [rows, setRows] = useState([]); useEffect(() => { send(id).then(setRows); }, [id]); return rows; } function View() { const [picked, setPicked] = useState(""); const rows = useAnswer(1, picked); return <input onChange={setPicked} value={rows} />; }`),
    reported("a layout effect", hook("React.useLayoutEffect(() => { send(id).then(setRows); }, [id]);")),
    reported("state", hook("useEffect(() => { send(key).then(setRows); }, [key]);"), "send", "key"),
    reported("a reducer", hook("useEffect(() => { send(state.page).then(setRows); }, [state.page]);"), "send", "state"),
    reported("a derived constant", hook("const path = `/rows/${id}`; useEffect(() => { send(path).then(setRows); }, [path]);")),
    reported("a memo", hook("const query = useMemo(() => ({ id }), [id]); useEffect(() => { send(query).then(setRows); }, [query]);")),
    reported("search parameters", effect("const query = new URLSearchParams(); query.set('id', id); send(query).then(setRows);")),
    reported("a method of the key", effect("send(id.trim()).then(setRows);")),
    reported("a local function that reads the key", effect("const path = () => `/rows/${id}`; send(path()).then(setRows);")),
    reported("a loader of the component", hook("const load = useCallback(async () => { setRows(await send(id)); }, [id]); useEffect(() => { load(); }, [load]);")),
    reported("a parameter of a function in the file", hook("const load = async (value) => { setRows(await send(value)); }; useEffect(() => { load(id); }, [id]);")),
    reported("a reader of the module", effect("read(id).then(setRows);", "async function read(value) { return send(`/rows/${value}`); }")),
    reported("a value of an earlier answer", loader("setRows(await build(found.owner));").replace("send(id)", "send(id)"), "build"),
    reported("state of which a member is a dependency", hook("useEffect(() => { send(state).then(setRows); }, [state.page]);"), "send", "state"),
    reported("a value looked up by the key", effect("send(LINKS[id]).then(setRows);", "const LINKS = {};")),
    reported("a list filled later", effect("const ids = []; ids.push(id); send(ids).then(setRows);")),
    reported("a ref that remembers the last key", effect("if (ref.current === id) return; ref.current = id; send(id).then(setRows);")),
    reported("a one-time branch that doesn't stop the request", effect("if (flag.current) { build(); } flag.current = true; send(id).then(setRows);")),
    reported("the second of two calls", effect("Promise.all([build(), send(id)]).then(([, found]) => { setRows(found); });")),
    reported("a fetch in the effect", effect("fetch(`/rows/${id}`).then((answer) => answer.json()).then(setRows);"), "fetch"),
    reported("a timer", effect("const timer = setTimeout(async () => { setRows(await send(id)); }, 200); return () => { clearTimeout(timer); };")),
    reported("polling", effect("const timer = window.setInterval(async () => { setRows(await send(id)); }, 200); return () => { clearInterval(timer); };")),
    reported("a transition in a timer", effect("setTimeout(() => { startTransition(async () => { setRows(await send(id)); }); }, 200);")),
    reported("a debounce", effect("const run = debounce(async () => { setRows(await send(id)); }, 200); run();")),
    reported("a client method named like one of a list", effect("build.find(id).then(setRows);"), "find"),
    reported("a method that takes the work", effect("build.run(() => id).then(setRows);"), "run"),
    reported("an action without the key", effect("send(id).then((found) => { dispatch({ type: 'loaded', found }); });")),
    reported("a receiver", hook("const receive = useCallback((found) => { ref.current = found; setRows(found); }, []); useEffect(() => { send(id).then((found) => { receive(found); }); }, [id]);")),
    reported("a receiver that is also used with a check", effect(`${GUARD} const receive = (found) => { setRows(found); }; send(id).then((found) => { if (current) receive(found); }); send(id).then((found) => { receive(found); }); ${CLEANUP}`)),
    reported("rows compared with something else", hook("useEffect(() => { send(id).then(setRows); }, [id]); const shown = rows.kind === 'a'; const sorted = rows.map((row) => build(row, id));")),
    reported("an updater that spreads", effect("send(id).then((found) => { setRows((shown) => ({ ...shown, found })); });")),
    reported("a copy of the answer", effect("send(id).then((found) => { setRows({ ...found }); });")),
    reported("a slot that isn't the key", effect("send(id).then((found) => { setRows((shown) => ({ ...shown, [LAST]: found })); });", "const LAST = build();")),
    reported("an updater that compares other values", effect("send(id).then((found) => { setRows((shown) => open === key ? shown : found); });")),
    reported("a row looked up without the key", hook("useEffect(() => { send(id).then(setRows); }, [id]); const best = rows.find((row) => row.best); const first = rows[0]; const other = build.get(rows, id);")),
    reported("a test of the answer", loader("if (!found.ok) return; if (found.length && Array.isArray(found) && build(found)) setRows(found);")),
    reported("a value of this run", loader("if (open && id !== '' && id.trim()) setRows(found);")),
    reported("a fallback", effect("const load = async () => { setRows((await send(id)) ?? []); }; load();")),
    reported("a try", effect("const load = async () => { try { setRows(await send(id)); } catch {} }; load();")),
    reported("a check before the await", effect(`${GUARD} const load = async () => { if (!current) return; setRows(await send(id)); }; load(); ${CLEANUP}`)),
    reported("a check before the last await", effect(`${GUARD} const load = async () => { const found = await send(id); if (!current) return; setRows(await found.json()); }; load(); ${CLEANUP}`)),
    reported("a ref that another effect clears", hook("useEffect(() => () => { flag.current = false; }, []); useEffect(() => { send(id).then((found) => { if (flag.current) setRows(found); }); }, [id]);")),
    reported("a ref that every run sets back", effect("flag.current = true; send(id).then((found) => { if (flag.current) setRows(found); }); return () => { flag.current = false; };")),
    reported("a ref that nobody writes", effect("send(id).then((found) => { if (ref.current) setRows(found); });")),
    reported("a busy flag", effect("if (flag.current) return; flag.current = true; const load = async () => { setRows(await send(id)); flag.current = false; }; load();")),
    reported("a signal that nobody aborts", effect("send(id, { signal: AbortSignal.timeout(500) }).then(setRows); return () => { ref.current.abort(); };")),
    reported("a signal without an abort", effect("const controller = new AbortController(); send(id, controller.signal).then(setRows);")),
    reported("a component with a constant key", page("<View id={id} key='rows' onPick={setId} />")),
    reported("a component with a constant key in braces", page("<View id={id} key={'rows'} onPick={setId} />")),
    reported("a component with a key in one place", page("<><View id={id} key={id} onPick={setId} /><View id={id} /></>")),
    reported("a member of the answer that looks like a ref", effect("send(id).then((found) => { if (found.current && found.items.some(build)) setRows(found); });")),
    reported("a helper that tests the answer", effect("const isGood = (list) => list.length > 0; send(id).then((found) => { if (isGood(found)) setRows(found); });")),
    reported("a method of a value of this run", loader("if (Boolean(open) && id.startsWith('a')) setRows(found);")),
    reported("a check around the start", effect(`${GUARD} const load = async () => { setRows(await send(id)); }; setTimeout(() => { if (current) load(); }, 200); ${CLEANUP}`)),
    reported("a check around the request", effect(`${GUARD} if (current) send(id).then((found) => { setRows(found); }); ${CLEANUP}`)),
    reported("a check before the request of a reader", effect(`${GUARD} const read = async () => { if (!current) return null; return await send(id); }; read().then(setRows); ${CLEANUP}`)),
    reported("a step that tests the answer", effect("send(id).then((found) => { if (!found.ok) throw new Error('no'); return found; }).then(setRows);")),
    reported("a helper that reads a value of this run", effect("const isOpen = () => open; send(id).then((found) => { if (isOpen()) setRows(found); });")),
    reported("a check before an await in a branch", effect(`${GUARD} const load = async () => { const found = await send(id); if (!current) return; if (found.more) { await build(); } setRows(found); }; load(); ${CLEANUP}`)),
    reported("a check before an await in the same branch", effect(`${GUARD} const load = async () => { const found = await send(id); if (!current) return; if (found.more) { setRows(await found.json()); return; } }; load(); ${CLEANUP}`)),
    reported("a check after the setter", effect(`${GUARD} const load = async () => { const found = await send(id); setRows(found); if (!current) return; build(); }; load(); ${CLEANUP}`)),
    failed("an unguarded failure", effect(`${GUARD} const load = async () => { const found = await send(id); if (current) setRows(found); }; load().catch(() => { setFailed(true); }); ${CLEANUP}`)),
    failed("an unguarded catch clause", effect(`${GUARD} const load = async () => { try { const found = await send(id); if (current) setRows(found); } catch { setFailed(true); } }; load(); ${CLEANUP}`)),
    failed("an abort that lands in the catch", effect("const controller = new AbortController(); send(id, controller.signal).then(setRows).catch(() => { setRows([]); }); return () => { controller.abort(); };")),
    failed("a failure that passes a finally clause", effect(`${GUARD} const load = async () => { try { const found = await send(id); if (current) setRows(found); } finally { build(); } }; load().catch(() => { setFailed(true); }); ${CLEANUP}`)),
    reported("a call that no-server-data-in-effect doesn't know", effect("send(id).then(setRows);"), "send", "id", "view.tsx", "query"),
    { name: "two effects", ...file(hook("useEffect(() => { send(id).then(setRows); }, [id]); useEffect(() => { build(key).then(setRows); }, [key]);")), errors: [{ messageId: "dropOldAnswer" }, { messageId: "dropOldAnswer" }] },
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-stale-effect-answer"])).resolves.toBeGreaterThan(0);
});
