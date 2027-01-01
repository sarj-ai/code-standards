import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-dropped-load-failure.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

const IMPORTS = 'import React, { useCallback, useEffect, useLayoutEffect, useState } from "react"; import { api, toast, usePolling } from "./lib";';
const LOADING_VIEW = "if (order === null) return <p>Loading…</p>;";
const VIEW = `${LOADING_VIEW} return <p>{order.title}</p>;`;
const ASK = "const r = await api.order(id);";
const GOOD = "if (r.ok) setOrder(r.data);";
const LIST = "return loading ? <p>…</p> : rows.length === 0 ? <p>No orders</p> : <List rows={rows} />;";

interface Parts {
  readonly start?: string;
  readonly states?: string;
  readonly view?: string;
}

const component = (body: string, { start = "null", states = "", view = VIEW }: Parts = {}): string =>
  `${IMPORTS} export function Card({ id, onFail }) { const [order, setOrder] = useState(${start}); const [failed, setFailed] = useState(false); ${states} ${body} ${view} }`;
const load = (body: string, parts?: Parts, before = ""): string =>
  component(`useEffect(() => { let live = true; ${before} const load = async () => { ${body} }; void load(); return () => { live = false; }; }, [id]);`, parts);
const list = (body: string, { start = "[]", flag = "loading, setLoading] = useState(true)", view = LIST, before = "" } = {}): string =>
  load(body, { states: `const [rows, setRows] = useState(${start}); const [${flag};`, view }, before);
const ROWS = "const r = await api.rows(id);";
const fold = (stored: string, view = LIST): string => list(`${ROWS} ${stored} setLoading(false);`, { view });
const shown = (view: string): string => load(`${ASK} ${GOOD}`, { view });

const report = (state: string, shown: string, better: string) => [{ messageId: "droppedFailure", data: { state, shown, better } }];
const loading = (better = "`setOrderFailed(!r.ok)`") => report("order", "keeps its loading view", better);
const empty = (better = "`setRowsFailed(!r.ok)`") => report("rows", "looks as if there were no data", better);
const file = (name: string, code: string) => ({ name, code, filename: "card.tsx" });
const loads = (name: string, code: string, better?: string) => ({ ...file(name, code), errors: loading(better) });
const looksEmpty = (name: string, code: string, better?: string) => ({ ...file(name, code), errors: empty(better) });

ruleTester({ lang: "tsx" }).run("no-dropped-load-failure", rule, {
  valid: [
    file("an else that stores the failure", load(`${ASK} ${GOOD} else setFailed(true);`)),
    file("the failure stored before the test", load(`${ASK} setFailed(!r.ok); ${GOOD}`)),
    file("the failure stored after the test", load(`${ASK} ${GOOD} setFailed(!r.ok);`)),
    file("the failure stored through a second name", load(`${ASK} const bad = !r.ok; setFailed(bad); ${GOOD}`)),
    file("the failure stored from the response behind the answer", load(`const res = await fetch(id); setFailed(!res.ok); const r = await res.json(); if (r) setOrder(r);`)),
    file("the failure thrown", load(`${ASK} if (!r.ok) throw new Error("failed"); setOrder(r.data);`)),
    file("the failure shown in a toast", load(`${ASK} if (!r.ok) { toast.error("failed"); return; } setOrder(r.data);`)),
    file("the failure given to a callback", load(`${ASK} if (!r.ok) { onFail(); return; } setOrder(r.data);`)),
    file("the failure returned to a caller", load(`${ASK} if (!r.ok) return false; setOrder(r.data);`)),
    file("the failure returned at the end", load(`${ASK} ${GOOD} return r.ok;`)),
    file("a request that is given a setter", load(`const r = await api.order(id, { onError: setFailed }); ${GOOD}`)),
    file("a local request that stores its own failure", load(`const r = await ask(); if (r !== null) setOrder(r);`, {}, "const ask = async () => { try { return await api.order(id); } catch { setFailed(true); return null; } };")),
    file("a then request that is given a setter", component(`useEffect(() => { void api.order(id, setFailed).then((r) => { ${GOOD} }); }, [id]);`)),
    file("a request from a hook that can hold the failure", load(`const r = await request(id); ${GOOD}`, { states: "const { error, request } = useRequest();" })),
    file("a default for the failed answer", load(`${ASK} ${GOOD} else setOrder({ title: "none" });`)),
    file("no test at all", load("setOrder(await api.order(id));")),
    file("a test of something else", load(`${ASK} if (live) setOrder(r.data);`)),
    file("a comparison of the answer", load(`${ASK} if (r.version > 2) setOrder(r.data);`)),
    file("a handler instead of an effect", component(`const load = async () => { ${ASK} ${GOOD} };`, { view: "if (order === null) return <p onClick={load}>Loading…</p>; return <p>{order.title}</p>;" })),
    file("a useEffect that isn't React's", load(`${ASK} ${GOOD}`).replace("useEffect, ", "").replace("usePolling", "useEffect")),
    file("a constant stored after a good answer", load(`${ASK} if (r.ok) setOrder("there");`)),
    file("a missing value that draws nothing", shown("if (order === null) return null; return <p>{order.title}</p>;")),
    file("a missing value that says so", shown("if (order === null) return <p>The order is not available</p>; return <p>{order.title}</p>;")),
    file("a loading view that a flag ends", shown("if (order === null && !failed) return <p>Loading…</p>; return <p>{order?.title}</p>;")),
    file("another state chooses inside the missing view", shown("if (order === null) return failed ? <p>Failed</p> : <p>Loading…</p>; return <p>{order.title}</p>;")),
    file("a loading view for a value that is there", shown("return order !== null ? <p>Loading…</p> : <p>None</p>;")),
    file("a loading prop of another component", shown("if (order === null) return <Form loading={failed} />; return <p>{order.title}</p>;")),
    file("a current account in Arabic is no loading text", shown("if (order === null) return <p>حساب جاري</p>; return <p>{order.title}</p>;")),
    file("a real default", load(`${ASK} ${GOOD}`, { start: '{ title: "none" }' })),
    file("a state of another component", `${IMPORTS} function useOrder(id) { const [order, setOrder] = useState(null); useEffect(() => { void api.order(id).then((r) => { ${GOOD} }); }, [id]); return order; } export function Card({ id }) { const order = useOrder(id); ${VIEW} }`),
    file("an interval", load(`${ASK} ${GOOD}`, {}, "const timer = setInterval(() => void load(), 5000);")),
    file("a timeout", load(`${ASK} ${GOOD}`, {}, "const timer = setTimeout(() => void load(), 5000);")),
    file("a polling hook", component(`const load = useCallback(async () => { ${ASK} ${GOOD} }, [id]); useEffect(() => { void load(); }, [load]); usePolling(load);`)),
    file("a loop that tries again", load(`while (live) { ${ASK} ${GOOD} await sleep(500); }`)),
    file("a second try after the first", load(`${ASK} if (r.ok) { setOrder(r.data); return; } setOrder(await api.backup(id));`)),
    file("a null answer that can mean no data", list("const r = await api.rows(id); if (r !== null) setRows(r); setLoading(false);")),
    file("a flag that only a good answer ends", list("const r = await api.rows(id); if (r.ok) { setRows(r.data); setLoading(false); }")),
    file("a flag that isn't about loading", list("const r = await api.rows(id); if (r.ok) setRows(r.data); setOpen(false);", { flag: "open, setOpen] = useState(true)" })),
    file("a flag that is set to its start", list("const r = await api.rows(id); if (r.ok) setRows(r.data); setLoading(true);")),
    file("a start that isn't empty", list("const r = await api.rows(id); if (r.ok) setRows(r.data); setLoading(false);", { start: "DEFAULT_ROWS" })),
    file("null that is tested after loading", list("const r = await api.rows(id); if (r.ok) setRows(r.data); setLoading(false);", { start: "null", view: "if (loading) return <p>…</p>; if (rows === null) return <p>Can't show the orders</p>; return <List rows={rows} />;" })),
    file("null that is handed to a child", list("const r = await api.rows(id); if (r.ok) setRows(r.data); setLoading(false);", { start: "null", view: "return loading ? <p>…</p> : <List rows={rows} />;" })),
    file("an extra that hides without data", list("const r = await api.rows(id); if (r.ok) setRows(r.data); setLoading(false);", { view: "if (loading || rows.length === 0) return null; return <List rows={rows} />;" })),
    file("a saved value stored after the test", list(`${ROWS} if (r.ok) { const more = await api.more(r); if (more.ok) { setRows(more.data); setLoading(false); return; } } setRows(SAVED); setLoading(false);`)),
    file("a notice for a state that the good answer also sets", list(`${ROWS} if (r.ok) { setRows(r.data); setThere(true); } setLoading(false);`, { flag: "loading, setLoading] = useState(true); const [there, setThere] = useState(false)", view: "return <div>{!there && <p>Not connected</p>}{rows.length === 0 ? <p>No orders</p> : <List rows={rows} />}</div>;" })),
    file("an empty part of an answer that is there", fold("setRows(r.items ?? []);")),
    file("an update that keeps the old rows", fold("setRows((old) => r ?? old ?? []);")),
    file("saved rows instead of a missing answer", fold("setRows(r ?? SAVED);")),
    file("a missing answer that is also stored", fold("setFailed(r === null); setRows(r ?? []);")),
    file("a missing answer that another state keeps", fold("setRows(r ?? []); setLast(r ?? id);", LIST).replace("const [rows", "const [last, setLast] = useState(null); const [rows")),
    file("a value that is not from the request", list("const r = await api.rows(id); setRows(SAVED ?? []); setRows(r);")),
    file("a list that hides when it is empty", fold("setRows(r ?? []);", "return <div>{rows.length === 0 ? null : <List rows={rows} />}</div>;")),
    file("a list that draws nothing of its own when it is empty", fold("setRows(r ?? []);", "return <List rows={rows} />;")),
    file("a list that is drawn when it has rows", fold("setRows(r ?? []);", "return <div>{rows.length > 0 && <List rows={rows} />}</div>;")),
    file("a class for an empty list", fold("setRows(r ?? []);", 'return <ul className={rows.length === 0 ? "h-4" : "h-8"}><List rows={rows} /></ul>;')),
    file("a rejection that empties the list and tells the person", list("try { setRows(await api.rows(id)); } catch { setRows([]); toast.error(id); }")),
    file("a list that is emptied before the request", list("setRows([]); setRows(await api.rows(id));")),
    file("a rejection of a handler", list("setRows(await api.rows(id));", { view: `const more = () => { api.rows(id).then(setRows).catch(() => setRows([])); }; ${LIST}` })),
    file("an answer that is stored in spite of a log", load(`${ASK} if (!r.ok) console.error(id); setOrder(r.data);`)),
    file("the failure stored after the early end", load(`${ASK} if (r.ok) { setOrder(r.data); return; } setFailed(true);`)),
    file("a part of the answer that isn't 2", load(`${ASK} if (r.version !== 2) setOrder(r.data);`)),
    file("a loader that the effect doesn't run", list("window.again = async () => { try { setRows(await api.rows(id)); } catch { setRows([]); } }; setRows(await api.rows(id));")),
    file("a list that is emptied after another answer", list("setRows(await api.rows(id));", { before: "void api.forget(id).then(() => setRows([]));" })),
    file("a good answer or saved rows", fold("setRows(r.ok ? r.data : SAVED);")),
    file("a part of an answer that is awaited in place", list("setRows((await api.rows(id)).items ?? []);")),
    file("a missing answer that is given to a callback", fold("onFail(r ?? null); setRows(r ?? []);")),
    file("a flag that ends after a rejection", component(`useEffect(() => { const load = async () => { ${ROWS} if (r.ok) { setRows(r.data); setLoading(false); } }; load().catch(() => setLoading(false)); }, [id]);`, { states: "const [rows, setRows] = useState([]); const [loading, setLoading] = useState(true);", view: LIST })),
    file("a flag that only a handler ends", component(`const load = async () => { ${ROWS} if (r.ok) setRows(r.data); }; useEffect(() => { void load(); }, [id]); const again = async () => { await load(); setLoading(false); };`, { states: "const [rows, setRows] = useState([]); const [loading, setLoading] = useState(true);", view: LIST })),
    file("a start that is missing", list(`${ROWS} if (r.ok) setRows(r.data); setLoading(false);`, { start: "" })),
    file("null that is tested beside a flag", list(`${ROWS} if (r.ok) setRows(r.data); setLoading(false);`, { start: "null", view: "return !rows || loading ? <p>Not there</p> : <List rows={rows.items} />;" })),
    file("another list that says it is empty", fold("setRows(r ?? []);", "return <div>{id.length === 0 && <p>No orders</p>}<List rows={rows} /></div>;")),
    file("a text for a short list", fold("setRows(r ?? []);", "return <div>{rows.length === 1 && <p>One order</p>}<List rows={rows} /></div>;")),
    file("a part of the state that isn't its length", fold("setRows(r ?? []);", "return <div>{!rows.open && <p>Closed</p>}<List rows={rows} /></div>;")),
    file("another part of the same answer stored", fold("setRows(data ?? []);").replace("const r =", "const { data, error } =").replace("setRows(data", "setFailed(error !== undefined); setRows(data")),
    file("another part stored with a default", fold("setRows(data ?? []);").replace("const r =", "const { data, error } =").replace("setRows(data", "setProblem(error ?? null); setRows(data").replace("const [rows", "const [problem, setProblem] = useState(null); const [rows")),
    file("another part in a then handler", component("useEffect(() => { void api.order(id).then(({ data, error }) => { setFailed(Boolean(error)); if (data) setOrder(data); }); }, [id]);")),
    file("the whole answer used before it is taken apart", load("const all = await Promise.all([api.order(id), api.rows(id)]); setFailed(all.some((one) => !one.ok)); const [first] = all; if (first.ok) setOrder(first.data);")),
    file("a request whose rejection shows a toast", load(`const r = await api.order(id).catch((error) => { console.error(error); toast.error("failed"); return null; }); if (r !== null) setOrder(r);`)),
    file("a request whose rejection another file handles", load(`const r = await api.order(id).catch(onFail); if (r !== null) setOrder(r);`)),
    file("a function of the file that shows a toast", `${load("const r = await read(id); if (r !== null) setOrder(r);")} async function read(id) { const r = await fetch(id); if (!r.ok) { toast.error("failed"); return null; } return r.json(); }`),
    file("null for nothing where a catch stores the failure", list("try { const r = await api.rows(id); setRows(r?.items ?? []); } catch { setFailed(true); } finally { setLoading(false); }")),
    file("null for nothing where the loader's catch stores the failure", component(`useEffect(() => { const load = async () => { ${ROWS} setRows(r ?? []); }; load().catch(() => setFailed(true)); }, [id]);`, { states: "const [rows, setRows] = useState([]); const [loading, setLoading] = useState(true);", view: LIST })),
    file("null for nothing where then has a second function", component("useEffect(() => { api.rows(id).then((r) => setRows(r ?? []), () => setFailed(true)); }, [id]);", { states: "const [rows, setRows] = useState([]); const [loading, setLoading] = useState(true);", view: LIST })),
    file("a missing value that is told after loading", shown("if (!failed && !order) return <p>It didn't load</p>; if (!order) return <Skeleton />; return <p>{order.title}</p>;")),
    file("a loading bay", shown('return <td>{order === null ? "No loading bay assigned" : order.title}</td>;')),
    file("an optional extra without a view for no data", list(`${ROWS} if (r.ok) setRows(r.data); setLoading(false);`, { view: "return loading ? <p>…</p> : <p>{rows.some((row) => row.id === id) ? <b>Note</b> : null}</p>;" })),
    file("a record whose missing entries say so", list(`${ROWS} if (r.ok) setRows(r.data); setLoading(false);`, { start: "{}", view: "return loading ? <p>…</p> : <p>{rows[id] === undefined ? <b>Not available</b> : rows[id]}</p>;" })),
    file("rows that are counted and have no view for no data", fold("setRows(r ?? []);", "const total = rows.map((row) => row.price); return <div>{total}<List rows={rows} /></div>;")),
    file("a flag that starts again before a good answer ends it", list(`setLoading(true); ${ROWS} if (r.ok) { setRows(r.data); setLoading(false); }`)),
    file("a loader that is only a name for a browser test", shown('if (order === null) return <p id="loader">The order is not available</p>; return <p>{order.title}</p>;')),
    file("an Arabic word that starts like loading", shown("if (order === null) return <p>جارية بلا عنوان</p>; return <p>{order.title}</p>;")),
    { ...file("a test file", load(`${ASK} ${GOOD}`)), filename: "card.test.tsx" },
  ],
  invalid: [
    loads("a good answer is the only one stored", load(`${ASK} ${GOOD}`)),
    loads("with a test for the current run", load(`${ASK} if (live && r.ok) setOrder(r.data);`)),
    loads("a test for the current run around it", load(`${ASK} if (live) { ${GOOD} }`)),
    loads("a null answer", load(`${ASK} if (r !== null) setOrder(r);`), "`setOrderFailed(r === null)`"),
    loads("a loosely compared answer", load(`${ASK} if (r != undefined) setOrder(r);`), "`setOrderFailed(r == undefined)`"),
    loads("a truthy answer", load(`${ASK} if (r) setOrder(r);`), "`setOrderFailed(!r)`"),
    loads("success instead of ok", load(`${ASK} if (r.success) setOrder(r.data);`), "`setOrderFailed(!r.success)`"),
    loads("more of the answer is needed", load(`${ASK} if (r.ok && r.data.title) setOrder(r.data);`)),
    loads("an early return", load(`${ASK} if (!r.ok) return; setOrder(r.data);`)),
    loads("an early return for a cancelled run or null", load(`${ASK} if (!live || r === null) return; setOrder(r);`), "`setOrderFailed(r === null)`"),
    loads("a failure that only reaches the console", load(`${ASK} if (!r.ok) { console.error(r.ok); return; } setOrder(r.data);`)),
    loads("an else that only reaches the console", load(`${ASK} ${GOOD} else console.error("failed");`)),
    loads("a catch for rejections only", load(`try { ${ASK} ${GOOD} } catch { setFailed(true); }`)),
    loads("another request after it", load(`${ASK} ${GOOD} const more = await api.more(id); if (more.ok) setMore(more.data);`, { states: "const [more, setMore] = useState([]);" })),
    loads("the body of a response", load("const res = await fetch(id); const r = await res.json(); if (r.ok) setOrder(r.data);")),
    loads("a then handler", component(`useEffect(() => { api.order(id).then((r) => { ${GOOD} }).catch(console.error); }, [id]);`)),
    loads("a chain of then handlers", component(`useEffect(() => { void fetch(id).then((res) => res.json()).then((r) => { ${GOOD} }); }, [id]);`)),
    loads("an async function that runs at once", component(`useEffect(() => { void (async () => { ${ASK} ${GOOD} })(); }, [id]);`)),
    loads("a useCallback that the effect calls", component(`const load = useCallback(async () => { ${ASK} ${GOOD} }, [id]); useEffect(() => { void load(); }, [load]);`)),
    loads("one report for a loader that two effects call", component(`const load = useCallback(async () => { ${ASK} ${GOOD} }, [id]); useEffect(() => { void load(); }, [load]); useEffect(() => { void load(); }, [failed]);`)),
    loads("useLayoutEffect", load(`${ASK} ${GOOD}`).replace("useEffect(()", "useLayoutEffect(()")),
    loads("React.useEffect", load(`${ASK} ${GOOD}`).replace("useEffect(()", "React.useEffect(()")),
    loads("a state without a start", load(`${ASK} ${GOOD}`, { start: "" })),
    loads("a handler that also stores the state", component(`useEffect(() => { void api.order(id).then((r) => { ${GOOD} }); }, [id]); const save = async () => { setOrder(await api.save(order)); };`)),
    loads("a fetch with its own deadline", load(`const r = await api.order(id, AbortSignal.timeout(5000)); ${GOOD}`)),
    loads("a missing value negated", shown("if (!order) return <p>Loading…</p>; return <p>{order.title}</p>;")),
    loads("a missing value or a loading flag", shown("if (failed || !order) return <p>Loading…</p>; return <p>{order.title}</p>;")),
    loads("a skeleton component", shown("return order === null ? <CardSkeleton /> : <p>{order.title}</p>;")),
    loads("a spinner for the other branch", shown('return order ? <p>{order.title}</p> : <i className="size-4 animate-spin" />;')),
    loads("a value with &&", shown("return <div>{order === null && <Spinner />}</div>;")),
    loads("a value with ??", shown("return <div>{order ?? <Spinner />}</div>;")),
    loads("a translated text", shown('if (order === null) return <p>{t("order.loading")}</p>; return <p>{order.title}</p>;')),
    loads("a text in a table of texts", shown("if (order === null) return <p>{COPY.loading}</p>; return <p>{order.title}</p>;")),
    loads("a label of a component", shown('if (order === null) return <Block label="Loading the order" />; return <p>{order.title}</p>;')),
    loads("an Arabic text", shown("if (order === null) return <p>جارٍ فتح الطلب…</p>; return <p>{order.title}</p>;")),
    looksEmpty("a flag that ends after both answers", list("const r = await api.rows(id); if (!live) return; if (r.ok) setRows(r.data); setLoading(false);")),
    looksEmpty("a flag that ends in finally", list("try { const r = await api.rows(id); if (r.ok) setRows(r.data); } finally { setLoading(false); }")),
    looksEmpty("a flag that ends before the early return", list("const r = await api.rows(id); if (!r.ok) { setLoading(false); return; } setRows(r.data); setLoading(false);")),
    looksEmpty("a flag that the caller ends", component(`useEffect(() => { const load = async () => { const r = await api.rows(id); if (r.ok) setRows(r.data); }; load().finally(() => setLoading(false)); }, [id]);`, { states: "const [rows, setRows] = useState([]); const [loading, setLoading] = useState(true);", view: LIST })),
    looksEmpty("a flag that becomes true", list("const r = await api.rows(id); if (r.ok) setRows(r.data); setLoaded(true);", { flag: "loaded, setLoaded] = useState(false)", view: "return loaded && rows.length === 0 ? <p>No orders</p> : <List rows={rows} />;" })),
    looksEmpty("a flag that the load itself starts", list("setLoading(true); const r = await api.rows(id); if (r.ok) setRows(r.data); setLoading(false);", { flag: "loading, setLoading] = useState(false)" })),
    looksEmpty("polling doesn't make it right", list("const r = await api.rows(id); if (r.ok) setRows(r.data); setLoading(false);", { before: "const timer = setInterval(() => void load(), 5000);" })),
    looksEmpty("null that is read past", list("const r = await api.rows(id); if (r.ok) setRows(r.data); setLoading(false);", { start: "null", view: "return loading ? <p>…</p> : <List rows={rows?.items ?? []} />;" })),
    looksEmpty("an empty Map", list("const r = await api.rows(id); if (r.ok) setRows(r.data); setLoading(false);", { start: "new Map<string, Row>()" })),
    loads("a loader that can call itself", load(`${ASK} ${GOOD} if (id > 3) void load();`)),
    looksEmpty("a flag that ends after an awaited loader", component(`useEffect(() => { const load = async () => { ${ROWS} if (r.ok) setRows(r.data); }; const start = async () => { await load(); setLoading(false); }; void start(); }, [id]);`, { states: "const [rows, setRows] = useState([]); const [loading, setLoading] = useState(true);", view: LIST })),
    looksEmpty("an else that stores an empty list", list(`${ROWS} if (r.ok) setRows(r.data); else setRows([]); setLoading(false);`)),
    looksEmpty("a null answer and a bad one", list(`${ROWS} if (r && r.ok) setRows(r.data); setLoading(false);`)),
    looksEmpty("a state that no notice asks for", list(`${ROWS} if (r.ok) { setRows(r.data); setThere(true); } setLoading(false);`, { flag: "loading, setLoading] = useState(true); const [there, setThere] = useState(false)" })),
    looksEmpty("ok taken out of the answer", list("const { data, ok } = await api.rows(id); if (ok) setRows(data); setLoading(false);"), "`setRowsFailed(!ok)`"),
    looksEmpty("null and an empty list drawn alike", list(`${ROWS} if (r.ok) setRows(r.data); setLoading(false);`, { start: "null", view: "return !rows || rows.items.length === 0 ? <p>No orders</p> : <List rows={rows.items} />;" })),
    looksEmpty("a missing answer stored as an empty list", fold("if (live) setRows(r ?? []);"), "`setRowsFailed(!r)`"),
    looksEmpty("the same with ||", fold("setRows(r || []);"), "`setRowsFailed(!r)`"),
    looksEmpty("a part of a missing answer", fold("setRows(r?.items ?? []);"), "`setRowsFailed(!r)`"),
    looksEmpty("a call on a missing answer", fold("setRows(r?.items.filter(Boolean) ?? []);"), "`setRowsFailed(!r)`"),
    looksEmpty("an answer that is awaited in place", list("setRows((await api.rows(id)) ?? []);"), "`setRowsFailed(!answer)`"),
    looksEmpty("a missing answer that empties two states", list(`${ROWS} setRows(r?.items ?? []); setNext(r?.next ?? null);`, { flag: "loading, setLoading] = useState(true); const [next, setNext] = useState(null)" }), "`setRowsFailed(!r)`"),
    looksEmpty("a good answer or an empty list", fold("setRows(r.ok ? r.data : []);")),
    looksEmpty("a rejection stored as an empty list", component("useEffect(() => { api.rows(id).then(setRows).catch(() => setRows([])); }, [id]);", { states: "const [rows, setRows] = useState([]);", view: "return rows.length === 0 ? <p>No orders</p> : <List rows={rows} />;" }), "`setRowsFailed(true)` here and `setRowsFailed(false)` after a good answer"),
    looksEmpty("a catch that stores an empty list and logs", list("try { setRows(await api.rows(id)); } catch (error) { console.error(error); setRows([]); }"), "`setRowsFailed(true)` here and `setRowsFailed(false)` after a good answer"),
    loads("a client that isn't from a hook", load(`const r = await client.order(id); ${GOOD}`, { states: "const client = createClient(id);" })),
    loads("a value and something else are needed", shown("return id && order !== null ? <p>{order.title}</p> : <p>Loading…</p>;")),
    loads("a list of skeletons", shown("if (order === null) return <div>{[1, 2].map((key) => <Skeleton key={key} />)}</div>; return <p>{order.title}</p>;")),
    looksEmpty("a component that hides for another reason", list(`${ROWS} if (r.ok) setRows(r.data); setLoading(false);`, { view: `if (id === null) return null; ${LIST}` })),
    looksEmpty("an early return that says it is empty", list(`${ROWS} if (r.ok) setRows(r.data); setLoading(false);`, { view: "if (rows.length === 0) return <p>No orders</p>; return <List rows={rows} />;" })),
    looksEmpty("null in a list of dependencies", list(`${ROWS} if (r.ok) setRows(r.data); setLoading(false);`, { start: "null", view: "useEffect(() => { document.title = id; }, [rows]); return loading ? <p>…</p> : <List rows={rows?.items} />;" })),
    loads("a part that is taken from a good answer", load("const { data, error } = await api.order(id); if (data) setOrder(data);"), "`setOrderFailed(!data)`"),
    loads("a request whose rejection is only logged", load(`const r = await api.order(id).catch((error) => { console.error(error); return null; }); if (r !== null) setOrder(r);`), "`setOrderFailed(r === null)`"),
    loads("a failure that is returned as null", load(`${ASK} if (!r.ok) return null; setOrder(r.data); return r.data;`)),
    loads("a request whose rejection goes to the console", load(`const r = await api.order(id).catch(console.error); if (r) setOrder(r);`), "`setOrderFailed(!r)`"),
    loads("a function of the file that builds its request", `${load("const r = await read(id); if (r !== null) setOrder(r);")} async function read(id) { const query = new URLSearchParams(); query.set("id", id); last = id; const r = await fetch(query); if (!r.ok) console.error(id); return r.ok ? r.json() : null; }`, "`setOrderFailed(r === null)`"),
    loads("the failure state of a catch that exists", load(`try { ${ASK} if (live && r.ok) setOrder(r.data); } catch { if (live) setFailed(true); }`)),
    loads("a value that is missing in two places", shown("if (!failed && !order) return <p>Loading…</p>; if (!order) return <Skeleton />; return <p>{order.title}</p>;")),
    looksEmpty("a catch that only logs beside a missing answer", list("try { const r = await api.rows(id); setRows(r ?? []); } catch (error) { console.error(error); }"), "`setRowsFailed(!r)`"),
    looksEmpty("a bad status where a catch stores rejections", list("try { const r = await api.rows(id); setRows(r.ok ? r.data : []); } catch { setFailed(true); }")),
    looksEmpty("rows that are filtered before they are drawn", fold("setRows(r ?? []);", "const open = useMemo(() => rows.filter((row) => row.open), [rows]); return <div>{loading ? null : !loading && open.length === 0 ? <p>No orders</p> : <List rows={open} />}</div>;"), "`setRowsFailed(!r)`"),
    loads("an interval of another component", `${load(`${ASK} ${GOOD}`)} function Clock() { setInterval(tick, 1000); return null; }`),
    loads("another answer of the same array stored", load("const [r, more] = await Promise.all([api.order(id), api.rows(id)]); setMore(more); if (r.ok) setOrder(r.data);", { states: "const [more, setMore] = useState(null);" })),
    loads("a handler that does nothing without a value", shown("const go = () => { if (!failed && !order) return; onFail(); }; if (order === null) return <p onClick={go}>Loading…</p>; return <p>{order.title}</p>;")),
    looksEmpty("a flag that ends before a catch that logs", component("useEffect(() => { api.rows(id).then((r) => { if (r.ok) setRows(r.data); setLoading(false); }).catch(console.error); }, [id]);", { states: "const [rows, setRows] = useState([]); const [loading, setLoading] = useState(true);", view: LIST })),
    looksEmpty("an early return inside try with a flag that ends in finally", list(`try { ${ROWS} if (!r.ok) return; setRows(r.data); } finally { setLoading(false); }`)),
    looksEmpty("loading and no data drawn alike", fold("setRows(r ?? []);", "return loading || rows.length === 0 ? <p>No orders</p> : <List rows={rows} />;"), "`setRowsFailed(!r)`"),
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-dropped-load-failure"])).resolves.toBeGreaterThan(0);
});
