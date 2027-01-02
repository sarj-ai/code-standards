// vitest: shared-module-graph
import { mkdirSync, mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-dropped-load-failure.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

const IMPORTS = 'import React, { useCallback, useEffect, useLayoutEffect, useMemo, useState } from "react"; import { api, toast, usePolling } from "./lib";';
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
const hookReport = (state: string, better: string) => [{ messageId: "hookDroppedFailure", data: { state, better } }];
const loading = (better = "`setOrderFailed(!r.ok)`") => report("order", "keeps its loading view", better);
const LOOKS = "looks as if there were no data";
const LOOKS_ZERO = "draws zeros as if there were no data";
const LOOKS_BLANK = "draws blank placeholders as if there were no data";
const empty = (better = "`setRowsFailed(!r.ok)`") => report("rows", "looks as if there were no data", better);
const zeros = (state: string, better: string) => report(state, LOOKS_ZERO, better);
const blanks = (state: string, better: string) => report(state, LOOKS_BLANK, better);
const file = (name: string, code: string) => ({ name, code, filename: "card.tsx" });
const loads = (name: string, code: string, better?: string) => ({ ...file(name, code), errors: loading(better) });
const looksEmpty = (name: string, code: string, better?: string) => ({ ...file(name, code), errors: empty(better) });
const REJECTED = "`setRowsFailed(true)` here and `setRowsFailed(false)` after a good answer";
const UNTESTED = `${REJECTED} (throw if \`!response.ok\`, because a refused request doesn't reach the \`catch\` by itself)`;
const FETCH = "const res = await fetch(id);";
const QUIET = "async () => { try { setRows(await api.rows(id)); } catch {} }";
const TOLD = "try { setRows(await api.rows(id)); setFailed(false); } catch { setFailed(true); }";
const TWO_STATES = "const [rows, setRows] = useState([]); const [loading, setLoading] = useState(true);";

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
    file("a state of another component", `${IMPORTS} function Other({ id }) { const [order, setOrder] = useState(null); useEffect(() => { void api.order(id).then((r) => { ${GOOD} }); }, [id]); return <p>{order?.title}</p>; } export function Card({ order }) { ${VIEW} }`),
    file("aria-busy false is not loading", shown('if (order === null) return <div aria-busy="false">Empty</div>; return <p>{order.title}</p>;')),
    file("aria-busy expression false is not loading", shown("if (order === null) return <div aria-busy={false}>Empty</div>; return <p>{order.title}</p>;")),
    file("same-file hook returning error channel", `${IMPORTS} function useOrder(id) { const [order, setOrder] = useState(null); const [error, setError] = useState(null); useEffect(() => { void api.order(id).then((r) => { ${GOOD} }); }, [id]); return { error, order }; } export function Card({ id }) { const { order } = useOrder(id); ${VIEW} }`),
    file("same-file hook optional enrichment over baseline", `${IMPORTS} function useQuote(id) { const [quote, setQuote] = useState(null); useEffect(() => { void api.order(id).then((r) => { if (r !== null) setQuote(r); }); }, [id]); return quote; } export function Card({ id, lite }) { const quote = useQuote(id); const price = quote?.price ?? lite?.price ?? 0; return <p>{price}</p>; }`),
    file("exported hook returning error state", `${IMPORTS} export function useOrders(id) { const [orders, setOrders] = useState(null); const [error, setError] = useState(null); useEffect(() => { void fetch(id).then((r) => r.json()).then((r) => { if (r) setOrders(r); }); }, [id]); return { error, orders }; }`),
    file("exported hook returning connected status", `${IMPORTS} export function useLive(id) { const [events, setEvents] = useState([]); const [connected, setConnected] = useState(false); useEffect(() => { const load = async () => { try { const r = await fetch(id); setEvents(await r.json()); setConnected(true); } catch { setConnected(false); } }; void load(); }, [id]); return { connected, events }; }`),
    file("exported hook falling back to parameter", `${IMPORTS} export function useFresh(call) { const [fresh, setFresh] = useState(null); useEffect(() => { void fetch(call.id).then((r) => r.json()).then((r) => { if (r) setFresh(r); }); }, [call.id]); return fresh ?? call; }`),
    file("exported hook starting from initial parameter", `${IMPORTS} export function useItem(id, initial) { const [item, setItem] = useState(initial); useEffect(() => { void fetch(id).then((r) => r.json()).then((r) => { if (r) setItem(r); }); }, [id]); return item; }`),
    file("exported hook with onError callback", `${IMPORTS} export function useItems(id, onError) { const [items, setItems] = useState([]); useEffect(() => { void fetch(id).then((r) => r.json()).then((r) => { if (r) setItems(r); }); }, [id]); return items; }`),
    file("exported hook posting rather than reading", `${IMPORTS} export function useInsight(id) { const [text, setText] = useState(null); useEffect(() => { const load = async () => { try { const r = await fetch(id, { method: "POST" }); setText(await r.json()); } catch {} }; void load(); }, [id]); return text; }`),
    file("exported hook reading Promise.resolve", `${IMPORTS} export function useLocal(id) { const [val, setVal] = useState(null); useEffect(() => { void Promise.resolve(id).then((r) => { if (r) setVal(r); }); }, [id]); return val; }`),
    file("exported hook with WebSocket transport", `${IMPORTS} export function useStream(id) { const [items, setItems] = useState([]); useEffect(() => { const ws = new WebSocket(id); void fetch(id).then((r) => r.json()).then((r) => { if (r) setItems(r); }); return () => ws.close(); }, [id]); return items; }`),
    file("exported hook not returning state", `${IMPORTS} export function usePrefetch(id) { const [val, setVal] = useState(null); useEffect(() => { void fetch(id).then((r) => r.json()).then((r) => { if (r) setVal(r); }); }, [id]); return true; }`),
    file("zero fallback with error state branch", load("try { const r = await fetch(id); setOrder(await r.json()); } catch { setFailed(true); }", { view: "if (failed && order === null) return <p>Failed</p>; return <p>{order?.total ?? 0}</p>;" })),
    file("zero fallback with empty state null branch", load("try { const r = await fetch(id); setOrder(await r.json()); } catch {}", { view: "if (order === null) return <p>Empty</p>; return <p>{order?.total ?? 0}</p>;" })),
    file("zero fallback not rendered in JSX", load("try { const r = await fetch(id); setOrder(await r.json()); } catch {}", { view: "const at = order?.at ?? 0; const exportCsv = () => console.log(at); return <button onClick={exportCsv} type=\"button\">Export</button>;" })),
    file("zero fallback after early null loading return with polling", load("try { const r = await fetch(id); setOrder(await r.json()); } catch {}", { view: "if (!order) return <p>Loading…</p>; return <p>{order.total || 0}</p>;" }, "const timer = setInterval(() => void load(), 5000);")),
    file("zero fallback after early return null guard", load("try { const r = await fetch(id); if (!r.ok) return; setOrder(await r.json()); } catch {}", { view: "if (!order) return null; return <p>{order?.total ?? 0}</p>;" })),
    file("zero fallback inside truthy ternary guard", load("try { const r = await fetch(id); if (!r.ok) return; setOrder(await r.json()); } catch {}", { view: "return <section>{order ? <span>{order?.total ?? 0}</span> : null}</section>;" })),
    file("zero fallback gated behind gt zero badge", load("try { const r = await fetch(id); if (!r.ok) return; setOrder(await r.json()); } catch {}", { view: "const unread = order?.unread ?? 0; return <header>{unread > 0 && <span>{unread}</span>}</header>;" })),
    file("zero fallback guarded by derived missing boolean", load("try { const r = await fetch(id); if (!r.ok) return; setOrder(await r.json()); } catch {}", { states: "const [loading, setLoading] = useState(true);", view: "const notLoaded = !loading && order === null; if (notLoaded) return <p role=\"alert\">Failed</p>; return <span>{order?.total ?? 0}</span>;" })),
    file("exported hook returning availability boolean set only on success", `${IMPORTS} export function useQuota(id) { const [quota, setQuota] = useState(null); const [available, setAvailable] = useState(true); useEffect(() => { setAvailable(false); const load = async () => { const r = await fetch(id); if (!r.ok) return; setQuota(await r.json()); setAvailable(true); }; void load(); }, [id]); return { available, quota }; }`),
    file("exported hook returning tuple with param fallback", `${IMPORTS} export function useFreshOrder(existing) { const [fresh, setFresh] = useState(null); const [loading, setLoading] = useState(true); useEffect(() => { const load = async () => { const r = await fetch(existing.id); if (r.ok) setFresh(await r.json()); setLoading(false); }; void load(); }, [existing.id]); return [fresh ?? existing, loading] as const; }`),
    file("exported hook with early return param fallback", `${IMPORTS} export function useFreshOrder(existing) { const [fresh, setFresh] = useState(null); useEffect(() => { const load = async () => { const r = await fetch(existing.id); if (r.ok) setFresh(await r.json()); }; void load(); }, [existing.id]); if (fresh !== null) return fresh; return existing; }`),
    file("exported hook with local const param alias fallback", `${IMPORTS} export function useFreshOrder(props) { const fallback = props.existing; const [fresh, setFresh] = useState(null); useEffect(() => { const load = async () => { const r = await fetch(fallback.id); if (r.ok) setFresh(await r.json()); }; void load(); }, [fallback.id]); return fresh ?? fallback; }`),
    file("same-file hook name collision with external member call", `${IMPORTS} function useAlerts() { const [rows, setRows] = useState(null); useEffect(() => { void fetch("/api/alerts").then((r) => r.json()).then((d) => { if (d) setRows(d); }); }, []); return rows; } export function Optional() { const extra = useAlerts(); return extra && extra.length > 0 ? <span>{extra.length}</span> : null; } export function Other() { const rows = externalClient.useAlerts(); if (rows === null) return <div className="animate-pulse">Loading…</div>; return <p>{rows.length}</p>; }`),
    file("separate unguarded polling effect bumping dependency tick", `${IMPORTS} export function Card({ id }) { const [order, setOrder] = useState(null); const [tick, setTick] = useState(0); useEffect(() => { const t = setInterval(() => setTick((n) => n + 1), 5000); return () => clearInterval(t); }, []); useEffect(() => { void api.order(id).then((r) => { ${GOOD} }); }, [id, tick]); ${VIEW} }`),
    file("zero fallback guarded by availability flag set only on success", load("try { const r = await fetch(id); if (r.ok) { setOrder(await r.json()); setAvailable(true); } } catch {} finally { setLoading(false); }", { states: "const [available, setAvailable] = useState(true); const [loading, setLoading] = useState(true);", view: "if (loading) return <p>Loading…</p>; if (!available) return <p role=\"alert\">Unavailable</p>; return <span>{order?.total ?? 0}</span>;" }, "setAvailable(false);")),
    file("zero-initialized stats object member gated behind gt zero badge", `${IMPORTS} const EMPTY_STATS = { unread: 0 }; function useStats() { const [stats, setStats] = useState(EMPTY_STATS); useEffect(() => { const load = async () => { try { const r = await fetch("/api/stats"); if (!r.ok) return; setStats(await r.json()); } catch {} }; void load(); }, []); return stats; } export function Header() { const stats = useStats(); return <header>{stats.unread > 0 && <span>{stats.unread}</span>}</header>; }`),
    file("zero fallback variable guarded by early return zero exit", load("try { const r = await fetch(id); if (!r.ok) return; setOrder(await r.json()); } catch {}", { view: "const unread = order?.unread ?? 0; if (unread === 0) return null; return <span>{unread}</span>;" })),
    file("zero fallback inside map callback after early null return", load("try { const r = await fetch(id); setOrder(await r.json()); } catch {}", { view: "if (!order) return null; return <ul>{[\"a\"].map((k) => <li key={k}>{order?.total ?? 0}</li>)}</ul>;" })),
    file("zero fallback inside inline render helper after early null return", load("try { const r = await fetch(id); setOrder(await r.json()); } catch {}", { view: "if (!order) return null; const renderCard = () => <span>{order?.total ?? 0}</span>; return <div>{renderCard()}</div>;" })),
    file("zero fallback gated inline with gt zero check", load("try { const r = await fetch(id); setOrder(await r.json()); } catch {}", { view: "return <div>{(order?.unread ?? 0) > 0 && <span>{order?.unread ?? 0}</span>}</div>;" })),
    file("zero fallback gated inline with ternary zero check", load("try { const r = await fetch(id); setOrder(await r.json()); } catch {}", { view: "return <div>{(order?.total ?? 0) === 0 ? null : <span>{order?.total ?? 0}</span>}</div>;" })),
    file("exported hook calling axios.post is not a GET read", `${IMPORTS} import axios from "axios"; export default function useSync(payload) { const [result, setResult] = useState(null); useEffect(() => { axios.post("/api/sync", payload).then((r) => { if (r.data) setResult(r.data); }).catch(() => {}); }, [payload]); return result; }`),
    file("zero fallback used as slice limit inside JSX", load("try { const r = await fetch(id); setOrder(await r.json()); } catch {}", { view: "return <ul>{[\"a\"].slice(0, order?.limit ?? 0).map((x) => <li key={x}>{x}</li>)}</ul>;" })),
    file("zero fallback guarded by derived positive presence flag", load("try { const r = await fetch(id); setOrder(await r.json()); } catch {}", { view: "const hasData = order !== null; if (!hasData) return null; return <span>{order?.total ?? 0}</span>;" })),
    file("zero-initialized stats guarded by positive success-only loaded flag", `${IMPORTS} const EMPTY_STATS = { total: 0 }; export function Card({ id }) { const [stats, setStats] = useState(EMPTY_STATS); const [loaded, setLoaded] = useState(false); const [loading, setLoading] = useState(true); useEffect(() => { const load = async () => { const r = await fetch(id); if (r.ok) { setStats(await r.json()); setLoaded(true); } setLoading(false); }; void load(); }, [id]); if (loading) return <p>Loading…</p>; return loaded ? <span>{stats.total}</span> : null; }`),
    file("zero fallback guarded by yoda null comparison", load("try { const r = await fetch(id); setOrder(await r.json()); } catch {}", { view: "if (null === order) return null; return <span>{order?.total ?? 0}</span>;" })),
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
    file("an update that keeps the old rows", fold("setRows((old) => r ?? old);")),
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
    file("a flag that ends after a rejection", component(`useEffect(() => { const load = async () => { ${ROWS} if (r.ok) { setRows(r.data); setLoading(false); } }; load().catch(() => setLoading(false)); }, [id]);`, { states: "const [rows, setRows] = useState(null); const [loading, setLoading] = useState(true);", view: "return loading ? <p>…</p> : <List rows={rows?.items ?? []} />;" })),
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
    file("an update that falls back to saved rows", fold("setRows((old) => r ?? old ?? SAVED);")),
    file("an update to an empty list with the failure stored", fold("setFailed(r === null); setRows((old) => r ?? old ?? []);")),
    file("a guard whose failure is stored", fold("if (Array.isArray(r)) setRows(r); else { setRows([]); setFailed(true); }")),
    file("a question about the answer that isn't a type guard", fold("if (isOpen(r)) setRows(r.items); else setRows([]);")),
    file("a guard after a response that was tested", list(`${FETCH} if (!res.ok) throw new Error("failed"); const r = await res.json(); setRows(Array.isArray(r) ? r : []); setLoading(false);`)),
    file("a failure emptied where a catch tells rejections", list(`try { ${ROWS} if (r) setRows(r); else setRows([]); } catch { setFailed(true); } setLoading(false);`)),
    file("a catch that stores the failure", list("try { setRows(await api.rows(id)); } catch { setFailed(true); } finally { setLoading(false); }")),
    file("a catch whose caller is told after it", list("try { setRows(await api.rows(id)); } catch {} onFail();")),
    file("a catch that the code after it returns from", list("try { setRows(await api.rows(id)); return true; } catch {} return false;")),
    file("a flag that only a good answer sets", list("try { setRows(await api.rows(id)); setThere(true); } catch {}", { flag: "there, setThere] = useState(false)", view: "return there ? rows.length === 0 ? <p>No orders</p> : <List rows={rows} /> : <p>Not there</p>;" })),
    file("a catch for a list without a view for no data", list("try { setRows(await api.rows(id)); } catch {} setLoading(false);", { view: "return <List rows={rows} />;" })),
    file("a catch for a list that starts with saved rows", list("try { setRows(await api.rows(id)); } catch {} setLoading(false);", { start: "SAVED" })),
    file("a catch for a list that starts unknown", list("try { setRows(await api.rows(id)); } catch {} setLoading(false);", { start: "null", view: "if (!rows) return <p>Not there</p>; return rows.length === 0 ? <p>No orders</p> : <List rows={rows} />;" })),
    file("a catch for a refresh in an interval", component("useEffect(() => { const timer = setInterval(() => { api.rows(id).then(setRows).catch(() => {}); }, 5000); return () => clearInterval(timer); }, [id]);", { states: "const [rows, setRows] = useState(SAVED);".replace("SAVED", "[]"), view: LIST })),
    file("a request that tells its own rejection before an empty catch", list('try { const r = await api.rows(id).catch((error) => { toast.error("failed"); throw error; }); setRows(r); } catch {} setLoading(false);')),
    file("a rejection that nobody catches", list("setRows(await api.rows(id)); setLoading(false);")),
    file("null that falls back to what the page was drawn with", list(`${ROWS} if (r.ok) setRows(r.data); setLoading(false);`, { start: "null", view: "return <List rows={rows?.items ?? drawn} />;" })),
    file("an optional tip", list(`${ROWS} if (r.ok) setRows(r.data); setLoading(false);`, { start: "null", view: "return rows?.text ? <p>{rows?.text}</p> : null;" })),
    file("a part of null that a child asks for", list(`${ROWS} if (r.ok) setRows(r.data); setLoading(false);`, { start: "null", view: "return loading ? <p>…</p> : <List rows={rows?.items} />;" })),
    file("a bad answer that empties a list without a view for no data", list(`${ROWS} if (r.ok) setRows(r.data); else setRows([]);`, { view: "return <List rows={rows} />;" })),
    file("a bad answer that empties another list", list(`${ROWS} if (r.ok) setRows(r.data); else setMore([]);`, { flag: "more, setMore] = useState([])" })),
    file("a catch that empties another list", list("try { setRows(await api.rows(id)); } catch { setMore([]); }", { start: "SAVED", flag: "more, setMore] = useState([])" })),
    file("a flag that ends in a catch", list(`try { ${ROWS} if (r.ok) setRows(r.data); } catch { setLoading(false); }`, { start: "null", view: "return loading ? <p>…</p> : <List rows={rows?.items ?? []} />;" })),
    file("a caught request that is given a setter", list("try { setRows(await api.rows(id, { onError: setFailed })); } catch {}")),
    file("a caught request with a setter before its body is read", list("try { const res = await api.ask(id, setFailed); setRows(await res.json()); } catch {}")),
    file("a promise that is given a setter", component("useEffect(() => { api.rows(id, setFailed).then(setRows).catch(() => {}); }, [id]);", { states: TWO_STATES, view: LIST })),
    file("a promise whose rejection another function takes", component("useEffect(() => { api.rows(id).then(setRows, onFail).catch(() => {}); }, [id]);", { states: TWO_STATES, view: LIST })),
    file("an awaited promise whose caller is told after it", list("await api.rows(id).then(setRows).catch(() => {}); onFail();")),
    file("another request in the catch", list("try { setRows(await api.rows(id)); } catch { setRows(await api.backup(id)); }")),
    file("another request in the function of catch", component("useEffect(() => { api.rows(id).then(setRows).catch(() => api.backup(id).then(setRows)); }, [id]);", { states: TWO_STATES, view: LIST })),
    file("a guard of a null answer that can mean no data", list(`${ROWS} if (Array.isArray(r)) setRows(r); setLoading(false);`)),
    file("an answer that only fills what a stream hasn't sent", load("const r = await api.order(id); if (r !== null) setOrder((old) => old ?? r);")),
    file("a quiet refresh in an interval after a load that tells", list(TOLD, { before: `const refresh = ${QUIET}; const timer = setInterval(refresh, 5000);` })),
    file("a quiet refresh in another effect", component(`const refresh = ${QUIET}; useEffect(() => { const load = async () => { ${TOLD} }; void load(); }, []); useEffect(() => { if (id > 0) void refresh(); }, [id]);`, { states: TWO_STATES, view: LIST })),
    file("a quiet refresh after a load whose caller tells", component(`const refresh = ${QUIET}; useEffect(() => { const load = async () => { setRows(await api.rows(id)); }; load().catch(() => setFailed(true)); }, []); useEffect(() => { void refresh(); }, [id]);`, { states: TWO_STATES, view: LIST })),
    file("a promise that the try doesn't await", list("try { api.rows(id).then(setRows); } catch {}")),
    file("a quiet refresh after a promise that tells", component(`const refresh = ${QUIET}; useEffect(() => { api.rows(id).then(setRows).catch(() => setFailed(true)); }, []); useEffect(() => { void refresh(); }, [id]);`, { states: TWO_STATES, view: LIST })),
    file("an effect outside a component", `${IMPORTS} const [order, setOrder] = useState(null); useEffect(() => { void api.order(1).then((r) => { ${GOOD} }); }, []);`),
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
    looksEmpty("a rejection stored as an empty list", component("useEffect(() => { api.rows(id).then(setRows).catch(() => setRows([])); }, [id]);", { states: "const [rows, setRows] = useState([]);", view: "return rows.length === 0 ? <p>No orders</p> : <List rows={rows} />;" }), REJECTED),
    looksEmpty("a catch that stores an empty list and logs", list("try { setRows(await api.rows(id)); } catch (error) { console.error(error); setRows([]); }"), REJECTED),
    loads("a client that isn't from a hook", load(`const r = await client.order(id); ${GOOD}`, { states: "const client = createClient(id);" })),
    loads("a value and something else are needed", shown("return id && order !== null ? <p>{order.title}</p> : <p>Loading…</p>;")),
    loads("a list of skeletons", shown("if (order === null) return <div>{[1, 2].map((key) => <Skeleton key={key} />)}</div>; return <p>{order.title}</p>;")),
    looksEmpty("a component that hides for another reason", list(`${ROWS} if (r.ok) setRows(r.data); setLoading(false);`, { view: `if (id === null) return null; ${LIST}` })),
    looksEmpty("an early return that says it is empty", list(`${ROWS} if (r.ok) setRows(r.data); setLoading(false);`, { view: "if (rows.length === 0) return <p>No orders</p>; return <List rows={rows} />;" })),
    looksEmpty("null in a list of dependencies", list(`${ROWS} if (r.ok) setRows(r.data); setLoading(false);`, { start: "null", view: "useEffect(() => { document.title = id; }, [rows]); return loading ? <p>…</p> : <List rows={rows?.items ?? []} />;" })),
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
    looksEmpty("an update that keeps the old rows or none", fold("setRows((old) => r ?? old ?? []);"), "`setRowsFailed(!r)`"),
    looksEmpty("an update with ||", fold("setRows((old) => r || old || []);"), "`setRowsFailed(!r)`"),
    looksEmpty("an update that stores none after a bad answer", list(`${ROWS} if (r.ok) setRows(r.data); else setRows((old) => old ?? []);`, { start: "null" })),
    looksEmpty("a bad answer that empties the list without a flag", list(`${ROWS} if (!r.ok) { setRows([]); return; } setRows(r.data);`)),
    looksEmpty("a type guard of a library", fold("if (isRecord(r) && Array.isArray(r.items)) setRows(r.items); else setRows((old) => old ?? []);"), "`setRowsFailed(!isRecord(r) || !Array.isArray(r.items))`"),
    looksEmpty("a type guard of the file", `${fold("if (isPage(r)) setRows(r.items); else setRows([]);")} function isPage(value: unknown): value is Page { return value !== null; }`, "`setRowsFailed(!isPage(r))`"),
    looksEmpty("a null answer that empties the list", fold("if (r) setRows(r); else setRows([]);"), "`setRowsFailed(!r)`"),
    looksEmpty("a catch that only ends the flag", list("try { const r = await api.rows(id); if (!live) return; setRows(r.items ?? []); setLoading(false); } catch { if (live) setLoading(false); }"), REJECTED),
    looksEmpty("an empty catch without a flag", list("try { setRows(await api.rows(id)); } catch {}", { view: "const last = useMemo(() => [...rows].reverse(), [rows]); return last.length === 0 ? <p>No orders</p> : <List rows={last} />;" }), REJECTED),
    looksEmpty("an empty catch of a promise", component("useEffect(() => { api.rows(id).then(setRows).catch(() => {}); }, [id]);", { states: TWO_STATES, view: LIST }), REJECTED),
    looksEmpty("a rejection that ends the flag", component(`useEffect(() => { const load = async () => { ${ROWS} if (r.ok) { setRows(r.data); setLoading(false); } }; load().catch(() => setLoading(false)); }, [id]);`, { states: TWO_STATES, view: LIST }), REJECTED),
    looksEmpty("an empty catch around the loader", component(`useEffect(() => { const load = async () => { ${ROWS} setRows(r); }; load().catch(() => {}); }, [id]);`, { states: TWO_STATES, view: LIST }), REJECTED),
    looksEmpty("a catch that gives the error to a logger", list("try { setRows(await api.rows(id)); } catch (error) { logger.error(error); } finally { setLoading(false); }"), REJECTED),
    looksEmpty("a catch in spite of polling", list("try { setRows(await api.rows(id)); } catch {}", { before: "const timer = setInterval(load, 5000);" }), REJECTED),
    looksEmpty("a body that is read without a test of its status", list(`try { ${FETCH} const r = await res.json(); setRows(r.items ?? []); } catch {}`), UNTESTED),
    looksEmpty("a body whose own status is no test", list(`try { ${FETCH} const r = await res.json(); setRows(r.items.filter((row) => (row.status || "open") !== "closed")); } catch {}`), UNTESTED),
    looksEmpty("a body that is read after a test of its status", list(`try { ${FETCH} if (res.status !== 200) throw new Error("failed"); const r = await res.json(); setRows(r.items); } catch {}`), REJECTED),
    looksEmpty("one report for a bad answer and a rejection", list(`try { ${ROWS} if (r.ok) setRows(r.data); } catch {} setLoading(false);`)),
    looksEmpty("a bad status that empties the list where a catch stores rejections", list(`try { ${ROWS} if (r.ok) setRows(r.data); else setRows([]); } catch { setFailed(true); }`)),
    looksEmpty("every part of a good answer", fold("if (r && r.items) setRows(r.items); else setRows([]);"), "`setRowsFailed(!r || !r.items)`"),
    looksEmpty("a list that starts unknown and is emptied by a catch", list("try { setRows(await api.rows(id)); } catch { setRows([]); }", { start: "null" }), REJECTED),
    looksEmpty("a failure state that is only set back", list("try { setRows(await api.rows(id)); setFailed(false); } catch { setLoading(false); }"), REJECTED),
    looksEmpty("code after a promise that isn't awaited", component("useEffect(() => { api.rows(id).then(setRows).catch(() => {}); onFail(); }, [id]);", { states: TWO_STATES, view: LIST }), REJECTED),
    looksEmpty("a body that is read after a test of ok", list(`try { ${FETCH} if (!res.ok) throw new Error("failed"); const r = await res.json(); setRows(r.items); } catch {}`), REJECTED),
    looksEmpty("a client that tests the status itself", list("try { setRows(await api.get(id).json()); } catch {}"), REJECTED),
    looksEmpty("a body that is read in the function that stores it", component("useEffect(() => { fetch(id).then(async (res) => { setRows(await res.json()); }).catch(() => {}); }, [id]);", { states: TWO_STATES, view: LIST }), UNTESTED),
    looksEmpty("a body that is read in a loader with a catch around it", component(`useEffect(() => { const load = async () => { ${FETCH} setRows(await res.json()); }; load().catch(() => {}); }, [id]);`, { states: TWO_STATES, view: LIST }), UNTESTED),
    loads("a type guard that a good answer needs", load(`${ASK} if (isRecord(r)) setOrder(r);`), "`setOrderFailed(!isRecord(r))`"),
    looksEmpty("an awaited promise with an empty catch", list("await api.rows(id).then(setRows).catch(() => {}); setLoading(false);"), REJECTED),
    looksEmpty("one quiet load that also runs in an interval", component(`const load = ${QUIET}; useEffect(() => { void load(); const timer = setInterval(load, 4000); return () => clearInterval(timer); }, []);`, { states: TWO_STATES, view: LIST }), REJECTED),
    looksEmpty("a quiet load beside a button that tells", component(`const load = ${QUIET}; const again = async () => { ${TOLD} }; useEffect(() => { void load(); }, []);`, { states: TWO_STATES, view: LIST }), REJECTED),
    looksEmpty("a quiet load beside another state's load that tells", component(`const load = ${QUIET}; useEffect(() => { void load(); }, []); useEffect(() => { api.order(id).then(setOrder).catch(() => setFailed(true)); }, [id]);`, { states: TWO_STATES, view: LIST }), REJECTED),
    looksEmpty("a quiet load beside another component's load that tells", `${component(`const load = ${QUIET}; useEffect(() => { void load(); }, []);`, { states: TWO_STATES, view: LIST })} function Other({ id }) { const [rows, setRows] = useState([]); const [failed, setFailed] = useState(false); useEffect(() => { const load = async () => { ${TOLD} }; void load(); }, []); return failed; }`, REJECTED),
    looksEmpty("a promise that the try awaits", list("try { await api.rows(id).then(setRows); } catch {}"), REJECTED),
    looksEmpty("a quiet catch inside a loader whose caller would tell", component(`const load = ${QUIET}; useEffect(() => { load().catch(() => setFailed(true)); }, []);`, { states: TWO_STATES, view: LIST }), REJECTED),
    looksEmpty("a quiet refresh after a quiet load", list("try { setRows(await api.rows(id)); } catch {}", { before: `const refresh = ${QUIET}; const timer = setInterval(refresh, 5000);` }), REJECTED),
    loads("aria-busy string true loading view", shown('if (order === null) return <div aria-busy="true"><img alt="" src="/logo.svg" /></div>; return <p>{order.title}</p>;')),
    loads("aria-busy boolean attribute loading view", shown('if (order === null) return <div aria-busy><img alt="" src="/logo.svg" /></div>; return <p>{order.title}</p>;')),
    loads("aria-busy expression true loading view", shown('if (order === null) return <div aria-busy={true}><img alt="" src="/logo.svg" /></div>; return <p>{order.title}</p>;')),
    loads("useMemo expression null-preserving alias", load(`${ASK} ${GOOD}`, { view: 'const store = useMemo(() => (order === null ? null : { ...order }), [order]); if (store === null) return <div aria-busy="true" />; return <p>{store.title}</p>;' })),
    loads("useMemo block null-preserving alias", load(`${ASK} ${GOOD}`, { view: 'const store = useMemo(() => { if (order === null) return null; return { ...order }; }, [order]); if (store === null) return <div aria-busy="true" />; return <p>{store.title}</p>;' })),
    loads("direct alias of nullable state", load(`${ASK} ${GOOD}`, { view: "const current = order; if (current === null) return <p>Loading…</p>; return <p>{current.title}</p>;" })),
    loads("same-file custom hook returning state directly", `${IMPORTS} function useOrder(id) { const [order, setOrder] = useState(null); useEffect(() => { void api.order(id).then((r) => { ${GOOD} }); }, [id]); return order; } export function Card({ id }) { const order = useOrder(id); ${VIEW} }`),
    loads("same-file custom hook returning object renamed by caller", `${IMPORTS} function useOrder(id) { const [order, setOrder] = useState(null); useEffect(() => { void api.order(id).then((r) => { ${GOOD} }); }, [id]); return { order }; } export function Card({ id }) { const { order: current } = useOrder(id); if (current === null) return <p>Loading…</p>; return <p>{current.title}</p>; }`),
    looksEmpty("same-file custom hook returning empty-view list in tuple", `${IMPORTS} function useRows(id) { const [rows, setRows] = useState([]); const [loading, setLoading] = useState(true); useEffect(() => { const load = async () => { ${ROWS} if (r.ok) setRows(r.data); setLoading(false); }; void load(); }, [id]); return [rows, loading]; } export function ListCard({ id }) { const [items, loading] = useRows(id); return loading ? <p>…</p> : items.length === 0 ? <p>No items</p> : <List rows={items} />; }`),
    { ...file("exported custom hook dropping failure", `${IMPORTS} export function useCalls(id) { const [calls, setCalls] = useState(null); useEffect(() => { const load = async () => { const r = await fetch(id); const data = await r.json(); if (data !== null) setCalls(data); }; void load(); }, [id]); return { calls }; }`), errors: hookReport("calls", "`setCallsFailed(data === null)`") },
    { ...file("exported custom hook returning via useMemo", `${IMPORTS} export function useCalls(id) { const [calls, setCalls] = useState(null); useEffect(() => { const load = async () => { const r = await fetch(id); const data = await r.json(); if (data !== null) setCalls(data); }; void load(); }, [id]); return useMemo(() => ({ calls }), [calls]); }`), errors: hookReport("calls", "`setCallsFailed(data === null)`") },
    { ...file("exported custom hook folding failure to null", `${IMPORTS} export function useProfile(id) { const [profile, setProfile] = useState(null); useEffect(() => { void fetch(id).then((res) => { setProfile(res.ok ? res.body : null); }); }, [id]); return { profile }; }`), errors: hookReport("profile", "`setProfileFailed(!res.ok)`") },
    { ...file("exported custom hook swallowing catch", `${IMPORTS} export function useSkills(id) { const [skills, setSkills] = useState([]); useEffect(() => { const load = async () => { try { const r = await fetch(id); setSkills(await r.json()); } catch {} }; void load(); }, [id]); return { skills }; }`), errors: hookReport("skills", "`setSkillsFailed(true)` here and `setSkillsFailed(false)` after a good answer (throw if `!response.ok`, because a refused request doesn't reach the `catch` by itself)") },
    { ...file("zero fallback KPI on swallowed catch", load("try { const r = await fetch(id); setOrder(await r.json()); } catch {}", { view: "const k = order?.kpis; return <div><span>{k?.total ?? 0}</span></div>;" })), errors: zeros("order", "`setOrderFailed(true)` here and `setOrderFailed(false)` after a good answer (throw if `!response.ok`, because a refused request doesn't reach the `catch` by itself)") },
    { ...file("zero fallback ternary rendered in JSX", load("try { const r = await fetch(id); setOrder(await r.json()); } catch {}", { view: "const avg = order ? Math.round(order.total / 2) : 0; return <div><span>{avg}</span></div>;" })), errors: zeros("order", "`setOrderFailed(true)` here and `setOrderFailed(false)` after a good answer (throw if `!response.ok`, because a refused request doesn't reach the `catch` by itself)") },
    { ...file("zero fallback on dropped status check", load("const r = await api.order(id); if (r.ok) setOrder(r.data); setLoading(false);", { states: "const [loading, setLoading] = useState(true);", view: "if (loading) return <p>…</p>; return <div><span>{order?.total ?? 0}</span></div>;" })), errors: zeros("order", "`setOrderFailed(!r.ok)`") },
    { ...file("bare nullable scalar zero fallback", load("try { const r = await fetch(id); setOrder((await r.json()).count); } catch {}", { view: "return <strong>{order ?? 0}</strong>;" })), errors: zeros("order", "`setOrderFailed(true)` here and `setOrderFailed(false)` after a good answer (throw if `!response.ok`, because a refused request doesn't reach the `catch` by itself)") },
    { ...file("dash placeholder fallback for nullable count", load("try { const r = await fetch(id); setOrder((await r.json()).count); } catch {}", { view: 'return <h2>{order?.toLocaleString("en-US") ?? "—"}</h2>;' })), errors: blanks("order", "`setOrderFailed(true)` here and `setOrderFailed(false)` after a good answer (throw if `!response.ok`, because a refused request doesn't reach the `catch` by itself)") },
    { ...file("same-file hook with zero-initialized constant object", `${IMPORTS} const EMPTY_STATS = { open: 0, total: 0 }; function useStats() { const [stats, setStats] = useState(EMPTY_STATS); useEffect(() => { const load = async () => { try { const r = await fetch("/api/stats"); if (!r.ok) return; setStats(await r.json()); } catch {} }; void load(); }, []); return stats; } export function Bar() { const stats = useStats(); return <strong>{stats.total}</strong>; }`), errors: zeros("stats", "`setStatsFailed(!r.ok)`") },
    loads("same-file hook read via non-destructured member access", `${IMPORTS} function useAlerts() { const [order, setOrder] = useState(null); useEffect(() => { void api.order(1).then((r) => { ${GOOD} }); }, []); return { order }; } export function Card() { const alerts = useAlerts(); if (alerts.order === null) return <div className="animate-pulse">Loading…</div>; return <p>{alerts.order.title}</p>; }`),
    looksEmpty("same-file hook destructured with default value", `${IMPORTS} function useAlerts() { const [rows, setRows] = useState(null); const [loading, setLoading] = useState(true); useEffect(() => { const load = async () => { ${ROWS} if (r.ok) setRows(r.data); setLoading(false); }; void load(); }, []); return { loading, rows }; } export function Card() { const { rows: alerts = [] } = useAlerts(); if (alerts.length === 0) return <p>No alerts</p>; return <p>{alerts.length}</p>; }`),
    { ...file("exported hook returning useMemo-derived state", `${IMPORTS} export function useSummary(id) { const [raw, setRaw] = useState(null); useEffect(() => { const load = async () => { try { const r = await fetch(id); if (!r.ok) return; setRaw(await r.json()); } catch {} }; void load(); }, [id]); const summary = useMemo(() => (raw === null ? null : { total: raw.total }), [raw]); return { summary }; }`), errors: hookReport("raw", "`setRawFailed(!r.ok)` here and `setRawFailed(true)` in the `catch`") },
    { ...file("exported hook dropped inside untested try catch advises both catch and response ok", `${IMPORTS} export function useCallState(id) { const [state, setState] = useState(null); useEffect(() => { const load = async () => { try { const r = await fetch(id); const data = await r.json(); if (data.state) setState(data.state); } catch {} }; void load(); }, [id]); return state; }`), errors: hookReport("state", "`setStateFailed(!data.state)` here and `setStateFailed(true)` in the `catch` (throw if `!response.ok`, because a refused request doesn't reach the `catch` by itself)") },
    loads("one-shot bootstrap effect beside separate post-load polling effect", `${IMPORTS} function useSession() { const [order, setOrder] = useState(null); useEffect(() => { void api.order(1).then((r) => { ${GOOD} }); }, []); useEffect(() => { if (order === null) return; const t = setInterval(() => void api.order(1), 5000); return () => clearInterval(t); }, [order]); return { order }; } export function Card() { const { order } = useSession(); ${VIEW} }`),
    { ...file("zero fallback after positive loading and null guard", load("try { const r = await fetch(id); setOrder(await r.json()); } catch {} finally { setLoading(false); }", { states: "const [loading, setLoading] = useState(true);", view: "if (loading && order === null) return <div>…</div>; return <span>{order?.total ?? 0}</span>;" })), errors: zeros("order", "`setOrderFailed(true)` here and `setOrderFailed(false)` after a good answer (throw if `!response.ok`, because a refused request doesn't reach the `catch` by itself)") },
    { ...file("zero fallback after derived positive loading and null guard", load("try { const r = await fetch(id); setOrder(await r.json()); } catch {} finally { setLoading(false); }", { states: "const [loading, setLoading] = useState(true);", view: "const firstLoad = loading && order === null; if (firstLoad) return <div>…</div>; return <span>{order?.total ?? 0}</span>;" })), errors: zeros("order", "`setOrderFailed(true)` here and `setOrderFailed(false)` after a good answer (throw if `!response.ok`, because a refused request doesn't reach the `catch` by itself)") },
    { ...file("exported hook setting payload-derived domain boolean still reports", `${IMPORTS} export function useCurrentUser() { const [user, setUser] = useState(null); const [isAdmin, setIsAdmin] = useState(false); const [loading, setLoading] = useState(true); useEffect(() => { const load = async () => { const res = await fetch("/api/me"); if (res.ok) { const body = await res.json(); setUser(body); setIsAdmin(body.role === "admin"); } setLoading(false); }; void load(); }, []); return { isAdmin, loading, user }; }`), errors: hookReport("user", "`setUserFailed(!res.ok)`") },
    { ...file("zero fallback inside JSX arithmetic expression", load("try { const r = await fetch(id); setOrder(await r.json()); } catch {} finally { setLoading(false); }", { states: "const [loading, setLoading] = useState(true);", view: "if (loading) return <div>…</div>; return <span>{(order?.total ?? 0) + (order?.pending ?? 0)}</span>;" })), errors: zeros("order", "`setOrderFailed(true)` here and `setOrderFailed(false)` after a good answer (throw if `!response.ok`, because a refused request doesn't reach the `catch` by itself)") },
  ],
});

const root = mkdtempSync(join(tmpdir(), "no-dropped-load-failure-"));
mkdirSync(join(root, "lib"));
const project = {
  "package.json": "{}",
  "tsconfig.json": `{ "compilerOptions": { "paths": { "@/*": ["./*"] } } }`,
  "lib/http.ts": `
    import { z } from "zod";
    export async function request({ url }: Options): Promise<Result> {
      let response: Response;
      try { response = await fetch(url); } catch (error) { return { error: String(error), ok: false }; }
      if (!response.ok) return { error: "http", ok: false };
      return { data: await response.json(), ok: true };
    }
    export async function requestWith404(url: string) {
      try {
        const res = await fetch(url);
        if (!res.ok) return { error: res.status === 404 ? "not_found" : "server", ok: false } as const;
        return { data: await res.json(), ok: true } as const;
      } catch {
        return { error: "offline", ok: false } as const;
      }
    }
    export async function requestFieldAsConst(url: string) {
      try {
        const res = await fetch(url);
        if (!res.ok) return { error: "http", ok: false as const };
        return { data: await res.json(), ok: true as const };
      } catch {
        return { error: "net", ok: false as const };
      }
    }
    export async function bodyOf(response: Response): Promise<unknown> {
      try { return await response.json(); } catch (error) { console.warn(error); return {}; }
    }
    export async function countedBody(response: Response) { try { return await response.json(); } catch (error) { report(error); return {}; } }
    export async function getJson(url: string) { try { const r = await fetch(url); return r.ok ? await r.json() : null; } catch { return null; } }
    export async function getKnown(url: string) { const r = await fetch(url); if (r.status === 404) return null; return r.ok ? r.json() : null; }
  `,
  "lib/client.ts": `
    import { toast } from "sonner";
    import { bodyOf, countedBody, getJson, getKnown, request, requestFieldAsConst, requestWith404 } from "./http";
    const Rows = z.object({ rows: z.array(Row) });
    const notifier = { fail: (msg: string) => { toast.error(msg); return {}; } };
    const reporter = { get: (status: number) => { toast.error(String(status)); return {}; } };
    const reportToast = async (r: Response) => { toast.error(String(r.status)); };
    async function parsedBody(response: Response) { try { return Rows.parse(await response.json()); } catch (error) { console.warn(error); return {}; } }
    async function notifyingBody(response: Response) { if (!response.ok) return notifier.fail(await response.text()); return await response.json(); }
    async function reporterGetBody(response: Response) { if (!response.ok) return reporter.get(response.status); return await response.json(); }
    async function callbackBody(response: Response, onFail: (r: Response) => Promise<void>) { if (!response.ok) { const _ = await onFail(response); return {}; } return await response.json(); }
    async function syncCallbackBody(response: Response, onFail: (r: Response) => unknown) { if (!response.ok) return onFail(response); return await response.json(); }
    async function asyncNoticeBody(response: Response, notice: { show: (msg: string) => Promise<void> }) { if (!response.ok) { const _ = await notice.show("failed"); return {}; } return await response.json(); }
    async function hooksBody(response: Response, hooks: { onError: (r: Response) => unknown }) { if (!response.ok) return hooks.onError(response); return await response.json(); }
    export async function rows(id: string) { const r = await request({ url: id }); return r.ok ? r.data.rows : []; }
    export async function rowsFrom404(id: string) { const r = await requestWith404(id); return r.ok ? r.data.rows : []; }
    export async function rowsWith404Comment(id: string) { /* not 404 */ const r = await request({ url: id }); return r.ok ? r.data.rows : []; }
    export async function rowsFieldAsConst(id: string) { const r = await requestFieldAsConst(id); return r.ok ? r.data.rows : []; }
    export async function rowsCast(id: string) { const body = await getJson(id); return body?.rows ?? ([] as Row[]); }
    export async function pageCast(id: string) { const body = await getJson(id); return body?.page ?? ({ rows: [], total: 0 } as Page); }
    export async function nullCast(id: string) { const body = await getJson(id); return body?.rows ?? (null as Row[] | null); }
    export async function deepEmpty(id: string) { const r = await request({ url: id }); return r.ok ? r.data : ${"{ a: ".repeat(25)}[]${" }".repeat(25)}; }
    export async function parsedRows(id: string) { const r = await fetch(id); const body = await parsedBody(r); return r.ok ? body.rows : []; }
    export async function rowsOrNull(id: string) { const r = await request({ url: id }); return r.ok ? r.data.rows : null; }
    export async function page(id: string) { const r = await request({ url: id }); return r.ok ? r.data : { marked: new Set(), next: null, rows: [], total: 0 }; }
    export async function record(id: string) { const r = await request({ url: id }); return r.ok ? r.data : {}; }
    export async function caught(id: string) { try { const r = await fetch(id); return Rows.parse(await r.json()).rows; } catch (error) { console.error(error); return []; } }
    export async function checked(id: string) { let r: Response; try { r = await fetch(id); } catch { return []; } const body = Rows.safeParse(await bodyOf(r)); return body.success ? body.data.rows : []; }
    export async function folded(id: string) { const body = await getJson(id); return body?.rows ?? []; }
    export const api = Object.freeze({ rows: async (id: string) => rows(id) });

    export async function throwing(id: string) { const r = await request({ url: id }); if (!r.ok) throw new Error(r.error); return r.data.rows.length > 0 ? r.data.rows : []; }
    export async function told(id: string) { const r = await request({ url: id }); if (!r.ok) { toast.error("failed"); return []; } return r.data.rows; }
    export async function toldByBody(id: string) { const r = await fetch(id); const body = await countedBody(r); return r.ok ? body.rows : []; }
    export async function toldByNotifier(id: string) { const r = await fetch(id); const body = await notifyingBody(r); return r.ok ? body.rows : []; }
    export async function toldByReporterGet(id: string) { const r = await fetch(id); const body = await reporterGetBody(r); return r.ok ? body.rows : []; }
    export async function toldByCb(id: string) { const r = await fetch(id); const body = await callbackBody(r, reportToast); return r.ok ? body.rows : []; }
    export async function toldBySyncCb(id: string) { const r = await fetch(id); const body = await syncCallbackBody(r, reportToast); return r.ok ? body.rows : []; }
    export async function toldByAsyncNotice(id: string, notice: { show: (msg: string) => Promise<void> }) { const r = await fetch(id); const body = await asyncNoticeBody(r, notice); return r.ok ? body.rows : []; }
    export async function toldByHooks(id: string, hooks: { onError: (r: Response) => unknown }) { const r = await fetch(id); const body = await hooksBody(r, hooks); return r.ok ? body.rows : []; }
    export async function logicalAnd(id: string) { const body = await getJson(id); return body && []; }
    export async function withStatus(id: string) { const r = await request({ url: id }); return r.ok ? { rows: r.data.rows, status: 200 } : { rows: [], status: 0 }; }
    export async function withStatusCode(id: string) { const r = await request({ url: id }); return r.ok ? { rows: r.data.rows, statusCode: 200 } : { rows: [], statusCode: 0 }; }
    export async function withHttpCode(id: string) { const r = await request({ url: id }); return r.ok ? { httpCode: 200, rows: r.data.rows } : { httpCode: 0, rows: [] }; }
    export async function withError(id: string) { const r = await request({ url: id }); return r.ok ? { detail: null, rows: r.data.rows } : { detail: new Error(), rows: [] }; }
    export async function tagged(id: string) { const r = await request({ url: id }); return r.ok ? r.data : { failed: true, rows: [] }; }
    export async function off(id: string) { if (!id) return []; const r = await request({ url: id }); if (!r.ok) throw new Error(r.error); return r.data.rows; }
    export async function missing(id: string) { const r = await fetch(id); if (!r.ok) return r.status === 404 ? [] : null; return r.json(); }
    export async function missingText(id: string) { const r = await requestWith404(id); return r.ok ? r.data.rows : r.error === "not_found" ? [] : null; }
    export async function missingName(id: string) { const r = await fetch(id); if (!r.ok) return r.status === NOT_FOUND ? [] : null; return r.json(); }
    export async function missingInside(id: string) { const body = await getKnown(id); return body ? body.rows : []; }
    export async function part(id: string) { const body = await getJson(id); if (!body) throw new Error("failed"); return body.rows ?? []; }
    export async function partOrNull(id: string) { const body = await getJson(id); if (body) return body.rows ?? []; return null; }
    export async function zero(id: string) { const r = await request({ url: id }); return r.ok ? r.data : { next: null, total: 0 }; }
    export async function notOk(id: string) { const r = await request({ url: id }); return r.ok ? r.data : { ok: false }; }
    export async function stored(id: string) { try { return JSON.parse(localStorage.getItem(id) ?? "[]"); } catch { return []; } }
  `,
};
for (const [path, text] of Object.entries(project)) writeFileSync(join(root, path), text);

const HELPERS = `import { api as client, caught, checked, deepEmpty, folded, logicalAnd, missing, missingInside, missingName, missingText, notOk, nullCast, off, page, pageCast, parsedRows, part, partOrNull, record, rows as getRows, rowsCast, rowsFieldAsConst, rowsFrom404, rowsOrNull, rowsWith404Comment, stored, tagged, throwing, told, toldByAsyncNotice, toldByBody, toldByCb, toldByHooks, toldByNotifier, toldByReporterGet, toldBySyncCb, withError, withHttpCode, withStatus, withStatusCode, zero } from "./client";`;
const KEPT = { start: "null" };
const screen = (name: string, code: string) => ({ name, code: `${HELPERS} ${code}`, filename: join(root, "lib", "card.tsx") });
const keep = (stored: string, parts: Parameters<typeof list>[1] = {}) => list(`${stored} setLoading(false);`, parts);
const hides = (name: string, code: string, helper: string, { answer = "`[]`", read = "r", state = "rows", shown = LOOKS }: { answer?: string; read?: string; state?: string; shown?: string } = {}) => ({
  ...screen(name, code),
  errors: [{
    messageId: "hiddenFailure",
    data: {
      answer, helper, shown, state,
      better: `\`set${state === "rows" ? "Rows" : "Order"}Failed(${read} === null)\``,
      repair: answer === "`null`" ? "Store" : `Return \`null\` or a tagged result for a failure in \`${helper}\`, and store`,
    },
  }],
});

ruleTester({ lang: "tsx" }).run("no-dropped-load-failure: a failure hidden by a request helper", rule, {
  valid: [
    ...["throwing", "told", "toldByBody", "toldByNotifier", "toldByReporterGet", "toldByCb", "toldBySyncCb", "toldByAsyncNotice", "toldByHooks", "logicalAnd", "off", "missing", "missingText", "missingName", "missingInside", "notOk", "part", "partOrNull", "stored", "zero", "unknown"].map((helper) => screen(`the helper ${helper}`, keep(`const r = await ${helper}(id); setRows(r);`))),
    screen("a helper whose answer includes a status field", keep("const r = await withStatus(id); setRows(r.rows); setStatus(r.status);", { flag: "loading, setLoading] = useState(true); const [status, setStatus] = useState(200)" })),
    screen("a helper whose answer includes a statusCode field", keep("const r = await withStatusCode(id); setRows(r.rows); setStatusCode(r.statusCode);", { flag: "loading, setLoading] = useState(true); const [statusCode, setStatusCode] = useState(200)" })),
    screen("a helper whose answer includes an httpCode field", keep("const r = await withHttpCode(id); setRows(r.rows); setHttpCode(r.httpCode);", { flag: "loading, setLoading] = useState(true); const [httpCode, setHttpCode] = useState(200)" })),
    screen("rows concatenated with fallback defaults", keep("const r = await getRows(id); setRows(r.concat(SAVED));")),
    screen("a helper whose answer includes a new Error", keep("const r = await withError(id); setRows(r.rows); setDetail(r.detail);", { flag: "loading, setLoading] = useState(true); const [detail, setDetail] = useState(null)" })),
    screen("a rest element from Promise.all", keep("const [, ...rest] = await Promise.all([api.rows(id), getRows(id)]); setRows(rest);")),
    screen("a spread element in Promise.all", keep("const others = [api.rows(id), api.rows(id)]; const [, r] = await Promise.all([...others, getRows(id)]); setRows(r);")),
    screen("null compared beside an unrelated binary condition", keep("const r = await rowsOrNull(id); setRows(r);", { ...KEPT, view: 'if (loading) return <p>…</p>; if (rows === null || id === "broken") return <p>Failed</p>; return rows.length === 0 ? <p>No orders</p> : <List rows={rows} />;' })),
    screen("null compared beside an error field on the same state", keep("const r = await rowsOrNull(id); setRows(r);", { ...KEPT, view: "if (loading) return <p>…</p>; if (rows === null || rows.error !== null) return <p>Failed</p>; return rows.items.length === 0 ? <p>No orders</p> : <List rows={rows.items} />;" })),
    screen("null guarded with && before checking empty length", keep("const r = await rowsOrNull(id); setRows(r);", { ...KEPT, view: "if (loading) return <p>…</p>; return rows !== null && rows.length === 0 ? <p>No orders</p> : rows !== null && rows.length > 0 ? <List rows={rows} /> : <p>Failed</p>;" })),
    screen("a helper whose answer says that it failed", keep("const r = await tagged(id); setRows(r.rows);")),
    screen("an answer that is tested", keep("const r = await getRows(id); setFailed(r.length === 0); setRows(r);")),
    screen("null that is tested", keep("const r = await rowsOrNull(id); setFailed(r === null); if (r !== null) setRows(r);")),
    screen("an answer that is given to a callback", keep("const r = await getRows(id); if (r.length === 0) onFail(); setRows(r);")),
    screen("a request that is given a setter", keep("const r = await getRows(id, setFailed); setRows(r);")),
    screen("a request in place that is given a setter", keep("setRows(await getRows(id, setFailed));")),
    screen("a part of null", keep("const r = await rowsOrNull(id); setRows(r.items);", { ...KEPT, view: "return !rows || rows.length === 0 ? <p>No orders</p> : <p>{rows.map(String)}</p>;" })),
    screen("rows that a function stores beside others", keep("show([...SAVED, ...await getRows(id)]);", { before: "const show = useCallback((r) => { setRows(r); }, []);" })),
    screen("a name that is made from itself", keep("var r = r.concat(await getRows(id)); setRows(r);")),
    screen("a list without a view for no data", keep("setRows(await getRows(id));", { view: "return <List rows={rows} />;" })),
    screen("rows that are added to others", keep("const r = [...SAVED, ...await getRows(id)]; setRows(r);")),
    screen("rows that another function makes", keep("const r = await getRows(id); setRows(merge(r));")),
    screen("a handler instead of an effect", component("const load = async () => { setRows(await getRows(id)); };", { states: TWO_STATES, view: LIST })),
    screen("another answer of the same array", keep("const [, r] = await Promise.all([getRows(id), api.rows(id)]); setRows(r);")),
    screen("the first answer of a race", keep("const [r] = await Promise.race([getRows(id)]); setRows(r);")),
    screen("null for a state that starts undefined", load("const r = await rowsOrNull(id); setOrder(r);", { start: "undefined", view: "if (order === undefined) return <p>Loading…</p>; return order === null ? <p>It didn't load</p> : <p>{order.title}</p>;" })),
    screen("null that has a view of its own", load("setOrder(await rowsOrNull(id));", { view: "if (order === null) return <p>It didn't load</p>; return <p>{order.title}</p>;" })),
    screen("null that only hides options", keep("setRows(await rowsOrNull(id));", { ...KEPT, view: "return <p>{(rows?.items ?? []).map(String)}</p>;" })),
    screen("null while an interval asks again", load("setOrder(await rowsOrNull(id));", {}, "const timer = setInterval(() => void load(), 5000);")),
    screen("a helper of the file that stores the failure", component("const ask = async () => { try { const r = await fetch(id); return await r.json(); } catch { setFailed(true); return []; } }; useEffect(() => { void ask().then(setRows); }, [id]);", { states: TWO_STATES, view: LIST })),
    { ...screen("a helper in a module that isn't there", keep("setRows(await getRows(id));")), filename: "card.tsx" },
  ],
  invalid: [
    hides("an imported helper", keep("const r = await getRows(id); if (!live) return; setRows(r);"), "getRows"),
    hides("an answer that is awaited in place", keep("setRows(await getRows(id));"), "getRows", { read: "answer" }),
    hides("a helper in an object", keep("const r = await client.rows(id); setRows(r);"), "client.rows"),
    hides("a promise that fills the state", component("useEffect(() => { void getRows(id).then(setRows); }, [id]);", { states: TWO_STATES, view: LIST }), "getRows", { read: "answer" }),
    hides("a then handler", component("useEffect(() => { void getRows(id).then((r) => { setRows(r); setLoading(false); }); }, [id]);", { states: TWO_STATES, view: LIST }), "getRows"),
    hides("the second of two requests", keep("const [saved, r] = await Promise.all([api.rows(id), getRows(id)]); setMore(saved); setRows(r);", { flag: "loading, setLoading] = useState(true); const [more, setMore] = useState([])" }), "getRows"),
    hides("a stored Promise.all destructured on the next line", keep("const all = await Promise.all([getRows(id), api.rows(id)]); const [r] = all; setRows(r);"), "getRows"),
    hides("two requests in a then handler", component("useEffect(() => { void Promise.all([api.rows(id), getRows(id)]).then(([, r]) => { setRows(r); }); }, [id]);", { states: TWO_STATES, view: LIST }), "getRows"),
    hides("rows that are sorted first", keep("const r = await getRows(id); setRows(r.filter(Boolean).toSorted());"), "getRows"),
    hides("rows that are sorted into a name", keep("const all = await getRows(id); const r = all.toSorted(); setRows(r);"), "getRows", { read: "all" }),
    hides("rows that are sorted directly on await", keep("const r = (await getRows(id)).toSorted(); setRows(r);"), "getRows", { read: "answer" }),
    hides("an object without data whose parts fill two states", keep("const r = await page(id); setRows(r.rows); setTotal(r.total);", { flag: "loading, setLoading] = useState(true); const [total, setTotal] = useState(0)" }), "page", { answer: "an object without data" }),
    hides("a part that is taken from an object without data", keep("const { rows: r } = await page(id); setRows(r);"), "page", { answer: "an object without data", read: "answer" }),
    hides("a part destructured inside Promise.all", keep("const [{ rows: r }] = await Promise.all([page(id)]); setRows(r);"), "page", { answer: "an object without data", read: "answer" }),
    hides("a hiding helper inside a try with an empty catch", keep("try { setRows(await getRows(id)); } catch {}"), "getRows", { read: "answer" }),
    hides("a helper whose inner request labels 404 in an error tag", keep("const r = await rowsFrom404(id); setRows(r);"), "rowsFrom404"),
    hides("a helper with 404 in a comment", keep("const r = await rowsWith404Comment(id); setRows(r);"), "rowsWith404Comment"),
    hides("a helper whose inner request uses ok: false as const", keep("const r = await rowsFieldAsConst(id); setRows(r);"), "rowsFieldAsConst"),
    hides("a helper casting an empty array fallback", keep("const r = await rowsCast(id); setRows(r);"), "rowsCast"),
    hides("a helper casting an empty page fallback", keep("const r = await pageCast(id); setRows(r.rows);"), "pageCast", { answer: "an object without data" }),
    hides("a helper casting a null fallback", load("const r = await nullCast(id); setOrder(r);"), "nullCast", { answer: "`null`", shown: "keeps its loading view", state: "order" }),
    hides("a deeply nested empty object fallback", keep("const r = await deepEmpty(id); setRows(r);"), "deepEmpty", { answer: "an object without data" }),
    hides("a helper that parses its body via a module schema in a reader", keep("const r = await parsedRows(id); setRows(r);"), "parsedRows"),
    hides("an empty record", keep("const r = await record(id); setRows(r);"), "record", { answer: "`{}`" }),
    hides("a helper that catches everything", keep("const r = await caught(id); setRows(r);"), "caught"),
    hides("a helper that tests the body", keep("const r = await checked(id); setRows(r);"), "checked"),
    hides("a helper that replaces null by an empty list", keep("const r = await folded(id); setRows(r);"), "folded"),
    hides("a rejection that is told beside it", keep("try { const r = await getRows(id); setRows(r); } catch { setFailed(true); }"), "getRows"),
    hides("a quiet poll", keep("const r = await getRows(id); setRows(r);", { before: "const timer = setInterval(() => void load(), 5000);" }), "getRows"),
    hides("null that keeps the loading view", load("const r = await rowsOrNull(id); if (live) setOrder(r);"), "rowsOrNull", { answer: "`null`", shown: "keeps its loading view", state: "order" }),
    hides("null and an empty list drawn alike", keep("const r = await rowsOrNull(id); setRows(r);", { ...KEPT, view: "return loading ? <p>…</p> : !rows || rows.length === 0 ? <p>No orders</p> : <p>{rows.map(String)}</p>;" }), "rowsOrNull", { answer: "`null`" }),
    hides("a helper of the same file", `${component("useEffect(() => { void ask(id).then(setRows); }, [id]);", { states: TWO_STATES, view: LIST })} async function ask(id) { const r = await fetch(id); return r.ok ? r.json() : []; }`, "ask", { read: "answer" }),
    hides("null hidden by helper drawn as zero KPI", keep("const r = await rowsOrNull(id); setRows(r);", { ...KEPT, view: "const k = rows?.kpis; return loading ? <p>…</p> : <div><span>{k?.total ?? 0}</span></div>;" }), "rowsOrNull", { answer: "`null`", shown: LOOKS_ZERO }),
    { ...screen("exported hook hiding failure via helper", `${IMPORTS} export function useRows(id) { const [rows, setRows] = useState([]); useEffect(() => { const load = async () => { const r = await getRows(id); setRows(r); }; void load(); }, [id]); return { rows }; }`), errors: [{ messageId: "hookHiddenFailure", data: { answer: "`[]`", helper: "getRows", state: "rows", repair: "Return `null` or a tagged result for a failure in `getRows`, and store", better: "`setRowsFailed(r === null)`" } }] },
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-dropped-load-failure"])).resolves.toBeGreaterThan(0);
});
