/** @fileoverview no-dropped-load-failure — the documentation and executable examples of `@sarj/no-dropped-load-failure`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_DROPPED_LOAD_FAILURE_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Give a load that fails a state of its own, so the screen doesn't keep loading or look empty",
  rationale:
    "`if (result.ok) setOrder(result.data)` in an effect knows that the load can fail, but tells nobody. While `order` is `null` the screen draws its loading view, so after a failure it loads for ever, without a message or a way to try again. If a loading flag ends in both cases, or the failure is stored as an empty value (`setOrders(answer ?? [])`, `.catch(() => setOrders([]))`), or a `catch` leaves the list as empty as it started, the failure looks like an empty list: people read \"no orders\" when nobody knows. A request helper can hide it earlier: after `return result.ok ? result.data.orders : []` the screen can't tell a failure from no orders.",
  remediation:
    "Store the outcome of every answer, good or bad, after the check for a cancelled run: `if (!current) return; setOrderFailed(!result.ok);`. Use the failure state that the component already has, such as the one that its `catch` sets, instead of a second one, and set it back to false after a good answer. An `else` of `if (current && result.ok)` also runs for a cancelled load and would report a failure that never happened. Draw the failure before the loading or empty view, with a button that loads again. `fetch` doesn't reject for a refused request (4xx or 5xx), so throw if `!response.ok` before the body is read, or the `catch` never runs. If a route answers a failure with 200, test the body too, such as its `ok`. If the load also runs again for a refresh or for another key, don't replace loaded data by the empty value: keep them and show the failure beside them. An empty value in place of a failed answer isn't a fix. If a request helper puts it there, let the helper return `null` or the tagged result for a failure, and test that in the component: `setOrdersFailed(orders === null); if (orders !== null) setOrders(orders);`. With a query library, its `error` already is this state.",
  category: "correctness",
  requiresTypeInformation: false,
  limitations: [
    "Only loads that `useEffect` or `useLayoutEffect` starts are read: the effect itself and the functions of the same component that it runs, also in `useCallback`, `.then` and `startTransition`. Event handlers, loads that are passed to another function, and hooks that take the loader as an argument are missed.",
    "A dropped failure is a test of the awaited answer (`result`, `result !== null`, `result.ok`, `result.ok === true`, `result.success`, a discriminated-union status such as `result.kind === \"ready\"`, `result.type === \"ready\"`, or `result.kind === \"unreachable\"`, or a type guard: `Array.isArray(result)`, `isRecord(result)`, `isObject(result)` or a function that the file declares with `x is …`) as `if (good) setX(…)`, or as `if (bad) return;` before the setter. `if (response.status === 200)`, `switch`, `result.ok && setX(…)`, a `throw` that an empty `catch` ends, and the answer of a second try after a first one failed are missed.",
    "A failure stored as an empty value is `setX(answer ?? [])`, `setX(answer?.list ?? [])`, `setX(good ? answer : [])`, an update such as `setX((old) => answer ?? old ?? [])`, or an empty value stored where the test fails or in a `catch`. `setX(answer.list ?? [])` is silent, because there the answer exists; so is an update that ends in the old value or adds to it, and `answer ?? []` if a `catch`, `.catch` or the second function of `.then` for the same request tells the failure, because `null` then means that there is nothing. A library that answers `undefined` for nothing stored, such as device storage, is reported if nobody handles its rejection.",
    "A request helper of this file or of another file of the package is read if it sends one request, itself or through another helper, and answers a refusal or an outage with `[]`, `{}`, an object of empty values such as `{ rows: [], total: 0 }`, or `null`. Its answer must reach the state untested: `setX(answer)`, `setX(answer.list)`, `setX(answer.filter(…))`, `.then(setX)`, or its place in `Promise.all([…])`. An empty value needs a view for no data. `null` needs a loading view or a view for no data that also covers null, and a state that starts as `null`: one that starts as `undefined` can draw null as the failure. Silent if the helper throws for a failure, tells it, marks it in its answer, or knows a 404 or `not found`, which may mean that there is nothing. A helper that answers with a constant such as `EMPTY_PAGE`, collects several requests, or sends them through a variable that can change, and an answer that another function or a spread puts into a new value, are missed.",
    "A `catch` or `.catch` that does no more than end a loading flag (including `setData((prev) => ({ ...prev, loading: false }))`), reset to an empty value, or log is reported if the list starts empty and has a view for no data, also when the load polls. It is silent if the good answer alone sets another state to a constant, such as `setReady(true)`; storing only a load time, as in `setLoadedAt(Date.now())`, doesn't count as telling the failure. It is also silent if another load that an effect starts fills the same state and tells its rejection, as with a quiet refresh after the first load, and for a request written directly in an inline function given to `setInterval`. A rejection that nobody catches, such as that of a promise that a `try` doesn't await, a state that stays `null` after the `catch`, and a `catch` more than one call away from the setter are missed. `no-log-only-catch` and `no-silent-promise-catch` can report the same `catch`; storing the failure answers them too.",
    "The component or a custom hook of the same file can show the consequence: a same-file hook that returns the loaded state (or a null-preserving `useMemo` derived from it) directly, in an object (destructured, with defaults, or read as `result.field`), or in a tuple is linked to its callers by binding identity. An exported custom hook (returning no JSX) or exported React Context Provider (including `memo`-wrapped providers, rendering `<Ctx.Provider value={…}>`, an aliased `Ctx.Provider`, or `<Ctx value={…}>` for a same-file `createContext` binding) that drops a server GET load's failure—including through an unshadowed bound `fetch` alias such as `globalThis.fetch.bind(globalThis)`—and exposes the loaded state without any effect-updated failure, error, status, available, ok, connected, reconnecting, failure-dispatch, or local-source fallback channel—and without handling the failure before rendering children or falling back to a prop, parameter, or local seed—is also reported, because consumers cannot tell a failed load from loading or empty data. Providers may initialize the loaded state as `null`, `undefined`, an empty collection, a zero-arg lazy initializer returning one, or a same-file empty-shell object (including `Object.freeze({ … })`) of empty values and loading flags. When a provider already shows a visible loading or empty symptom of its own, that primary finding is reported instead. Non-exported internal providers and states seeded with non-empty defaults stay silent.",
    "Loading: the state starts as `null` or `undefined`, and the branch for the missing value (or a null-preserving `useMemo` or alias derived from it) has `aria-busy` (`true`), a component, class or key named after loading, such as a skeleton or a spinner, or a text or `label` that starts with loading in English or Arabic. A list whose `length === 0` is the loading view is missed.",
    "Loading is silent if the loading effect (or a top-level polling hook, or another unguarded effect updating one of its dependencies) has an interval, a timeout or a call named after polling or a retry: the next answer can repair the screen. A separate effect that only polls after the state is already loaded does not silence a one-shot initial load. It is also silent if the component draws an element for the missing value together with another condition, as in `if (!loading && !order)`. A socket that fills the same state, and a view that a timer hook or a store outside the component ends, aren't seen. The empty view is reported in spite of polling, because it is wrong until then.",
    "Empty, zeros or blank placeholders after a test or catch: a boolean state named after loading, such as `loading`, `busy` or `ready`, must end for a failure too (unless the state starts as a zero-initialized stats object with no loading flag); the answer must be tested by `ok` or `success`, because a `null` answer can mean that there is no data; and the state must start empty and have a view for no data, start as a zero-initialized object whose zero fields render in JSX, or start as `null` that renders unguarded JSX zero or dash placeholders (`count ?? 0`, `data?.total ?? 0`, `count?.toLocaleString() ?? \"—\"`, `data ? data.total : 0`) without an early null return, truthy guard, positivity guard (`n > 0`), or non-loading null branch. A non-JSX `?? 0`, a fallback chain to another value (`quote?.price ?? lite?.price ?? 0`), or an uncaught bare `.then()` with no `.catch()` stays silent. Silent if the component asks with `!` for another boolean state that the good answer sets.",
    "A view for no data is an element that the file draws for `x.length === 0`, where `x` is the state, a name made from it, or a prop of the same name. Another component in the file with a prop of that name counts too, even if the state never reaches it. Lists that disappear when they are empty are silent, as optional extras.",
    "Silent if the failure reaches anything but a loading flag, the console, `log`, `logger` or an empty value: another setter, a callback, a toast, a redirect, a `throw`, a returned value other than `null`, a second value for the same state, or any other use of the answer or of a part taken from it in the same `{ data, error }`, even one that only reads its status for a log. Whether anybody is told is not checked: a state that nothing reads and a call that only counts the failure are believed. Also if the request is given a setter, has a `.catch` that tells the failure, is a function of the file that does more than read, log or return, or comes from a hook called in the component.",
    "A failure that is told elsewhere is not seen and the load is reported: a request helper of another file that shows its own toast or writes to a store, a parent that loads again through a changed prop, or a `readBody` in `fetch(…).then(readBody).then(store)` that already stores it.",
  ],
  examples: [
    {
      id: "failure-has-a-state",
      title: "Store the failure and show it",
      outcome: "no-match",
      files: [{
        path: "src/order-card.tsx",
        source: `import { useEffect, useState } from "react";
import { fetchOrder, type Order } from "./orders";

export function OrderCard({ id }: { readonly id: string }) {
  const [order, setOrder] = useState<Order | null>(null);
  const [failed, setFailed] = useState(false);
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    let current = true;
    const load = async () => {
      const result = await fetchOrder(id);
      if (!current) return;
      setFailed(!result.ok);
      if (result.ok) setOrder(result.data);
    };
    void load();
    return () => { current = false; };
  }, [id, attempt]);
  if (failed) return <button onClick={() => { setAttempt(attempt + 1); }} type="button">The order didn't load. Try again</button>;
  if (order === null) return <p>Loading order…</p>;
  return <p>{order.title}</p>;
}
`,
      }],
      focusPath: "src/order-card.tsx",
      expectedCount: 0,
      public: true,
    },
    {
      id: "failure-keeps-loading",
      title: "Do not drop a failed answer",
      outcome: "match",
      files: [{
        path: "src/order-card.tsx",
        source: `import { useEffect, useState } from "react";
import { fetchOrder, type Order } from "./orders";

export function OrderCard({ id }: { readonly id: string }) {
  const [order, setOrder] = useState<Order | null>(null);
  useEffect(() => {
    let current = true;
    const load = async () => {
      const result = await fetchOrder(id);
      if (current && result.ok) setOrder(result.data);
    };
    void load();
    return () => { current = false; };
  }, [id]);
  if (order === null) return <p>Loading order…</p>;
  return <p>{order.title}</p>;
}
`,
      }],
      focusPath: "src/order-card.tsx",
      expectedCount: 1,
      public: true,
    },
    {
      id: "helper-gives-null-for-failure",
      scenarioId: "request-helper",
      title: "Let a request helper tell a failure from no data",
      outcome: "no-match",
      files: [{
        path: "src/order-list.tsx",
        source: `import { useEffect, useState } from "react";
import { fetchOrders, type Order } from "./orders";

export function OrderList() {
  const [orders, setOrders] = useState<readonly Order[]>([]);
  const [loading, setLoading] = useState(true);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    const load = async () => {
      const next = await fetchOrders();
      setFailed(next === null);
      if (next !== null) setOrders(next);
      setLoading(false);
    };
    void load();
  }, []);
  if (loading) return <p>Loading orders…</p>;
  if (failed) return <p>The orders didn't load</p>;
  return orders.length === 0 ? <p>No orders yet</p> : <ul>{orders.map((order) => <li key={order.id}>{order.title}</li>)}</ul>;
}
`,
      }, {
        path: "src/orders.ts",
        source: `import { request } from "./request";

export interface Order { readonly id: string; readonly title: string }
export async function fetchOrders(): Promise<readonly Order[] | null> {
  const result = await request("/api/orders");
  return result.ok ? result.data : null;
}
`,
      }, {
        path: "src/request.ts",
        source: `import { z } from "zod";

const OrdersSchema = z.array(z.object({ id: z.string(), title: z.string() }));

export async function request(url: string) {
  try {
    const response = await fetch(url);
    if (!response.ok) return { ok: false } as const;
    return { data: OrdersSchema.parse(await response.json()), ok: true } as const;
  } catch {
    return { ok: false } as const;
  }
}
`,
      }],
      focusPath: "src/order-list.tsx",
      expectedCount: 0,
      public: true,
    },
    {
      id: "helper-hides-failure",
      scenarioId: "request-helper",
      title: "Do not answer a failure with an empty list",
      outcome: "match",
      files: [{
        path: "src/order-list.tsx",
        source: `import { useEffect, useState } from "react";
import { fetchOrders, type Order } from "./orders";

export function OrderList() {
  const [orders, setOrders] = useState<readonly Order[]>([]);
  const [loading, setLoading] = useState(true);
  useEffect(() => {
    const load = async () => {
      const next = await fetchOrders();
      setOrders(next);
      setLoading(false);
    };
    void load();
  }, []);
  if (loading) return <p>Loading orders…</p>;
  return orders.length === 0 ? <p>No orders yet</p> : <ul>{orders.map((order) => <li key={order.id}>{order.title}</li>)}</ul>;
}
`,
      }, {
        path: "src/orders.ts",
        source: `import { request } from "./request";

export interface Order { readonly id: string; readonly title: string }
export async function fetchOrders(): Promise<readonly Order[]> {
  const result = await request("/api/orders");
  return result.ok ? result.data : [];
}
`,
      }, {
        path: "src/request.ts",
        source: `import { z } from "zod";

const OrdersSchema = z.array(z.object({ id: z.string(), title: z.string() }));

export async function request(url: string) {
  try {
    const response = await fetch(url);
    if (!response.ok) return { ok: false } as const;
    return { data: OrdersSchema.parse(await response.json()), ok: true } as const;
  } catch {
    return { ok: false } as const;
  }
}
`,
      }],
      focusPath: "src/order-list.tsx",
      expectedCount: 1,
      public: true,
    },
    {
      id: "provider-exposes-failure",
      scenarioId: "context-provider",
      title: "Expose a failure state in a Context Provider",
      outcome: "no-match",
      files: [{
        path: "src/orders-provider.tsx",
        source: `import { createContext, type ReactNode, useEffect, useState } from "react";

interface Order { readonly id: string; readonly title: string }
interface OrdersContextValue { readonly failed: boolean; readonly loading: boolean; readonly orders: readonly Order[] }

const OrdersContext = createContext<OrdersContextValue | null>(null);

export function OrdersProvider({ children }: { readonly children: ReactNode }) {
  const [orders, setOrders] = useState<readonly Order[]>([]);
  const [loading, setLoading] = useState(true);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    let current = true;
    const load = async () => {
      try {
        const res = await fetch("/api/orders");
        if (!res.ok) throw new Error("failed");
        const next = (await res.json()) as Order[];
        if (!current) return;
        setFailed(false);
        setOrders(next);
      } catch {
        if (current) setFailed(true);
      } finally {
        if (current) setLoading(false);
      }
    };
    void load();
    return () => { current = false; };
  }, []);
  return <OrdersContext.Provider value={{ failed, loading, orders }}>{children}</OrdersContext.Provider>;
}
`,
      }],
      focusPath: "src/orders-provider.tsx",
      expectedCount: 0,
      public: true,
    },
    {
      id: "provider-drops-failure",
      scenarioId: "context-provider",
      title: "Do not drop a load failure inside a Context Provider",
      outcome: "match",
      files: [{
        path: "src/orders-provider.tsx",
        source: `import { createContext, type ReactNode, useEffect, useState } from "react";

interface Order { readonly id: string; readonly title: string }
interface OrdersContextValue { readonly loading: boolean; readonly orders: readonly Order[] }

const OrdersContext = createContext<OrdersContextValue | null>(null);

export function OrdersProvider({ children }: { readonly children: ReactNode }) {
  const [orders, setOrders] = useState<readonly Order[]>([]);
  const [loading, setLoading] = useState(true);
  useEffect(() => {
    let current = true;
    const load = async () => {
      try {
        const res = await fetch("/api/orders");
        if (current && res.ok) setOrders((await res.json()) as Order[]);
      } finally {
        if (current) setLoading(false);
      }
    };
    void load();
    return () => { current = false; };
  }, []);
  return <OrdersContext.Provider value={{ loading, orders }}>{children}</OrdersContext.Provider>;
}
`,
      }],
      focusPath: "src/orders-provider.tsx",
      expectedCount: 1,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
