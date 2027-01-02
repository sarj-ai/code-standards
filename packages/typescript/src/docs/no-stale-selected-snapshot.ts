/** @fileoverview no-stale-selected-snapshot — the documentation and executable examples of `@sarj/no-stale-selected-snapshot`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_STALE_SELECTED_SNAPSHOT_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Do not keep an unsynced snapshot copy of an item from a live-refreshed collection in state",
  rationale:
    "When a component polls or streams a collection (via `setInterval`, recursive `setTimeout` polling loops, `useInterval`, `usePoll`, `useQuery` with `refetchInterval`, `useSWR` with `refreshInterval`, `EventSource`, or `WebSocket`) and stores the whole clicked row in `useState<Row | null>(null)` to render a detail panel or modal, the backing table updates on each refresh while the open detail panel stays frozen on the old object reference. Users see outdated status, counts, or transcripts and are offered actions that are no longer valid (such as confirming or cancelling an already-cancelled record).",
  remediation:
    "Store only the selected item's stable identifier in state (`useState<string | null>(null)`) and derive the live item during render (`const selected = rows.find((row) => row.id === selectedId) ?? null`). For server-paged or filtered lists where the selected item might leave the current page, keep the snapshot only as a fallback behind a live lookup (`const current = rows.find((row) => row.id === selected?.id) ?? selected`) and render `current`, or fetch the item's detail by ID.",
  category: "correctness",
  requiresTypeInformation: false,
  limitations: [
    "Only detects live-refreshed collections updated inside the same component via `setInterval`, self-rescheduling `setTimeout` polling loops, `useInterval`, `usePoll` / `usePolling`, `useQuery` (and its TanStack Query variants) with a non-disabled `refetchInterval` (and without `enabled: false`), `useSWR` / `useSWRInfinite` with a non-disabled `refreshInterval`, `EventSource`, or `WebSocket`. Collections refreshed in a parent component, external store, or custom hook whose name does not match these patterns are not tracked.",
    "Only inspects `useState` initialized to `null`, `undefined`, or no argument whose type annotation is not purely primitive or a collection container, and requires the state to render at least two distinct non-ID data properties in JSX (directly, via precomputed render locals, or via a local render helper) or be passed directly as a prop to a detail component.",
    "Stays silent for edit/wizard form seeds (state named `editing*`/`draft*`/`resuming*`/`renaming*`, props named `initial*`/`default*`, or `*Form`/`*Wizard`/`*Editor` components), confirmation/delete dialogs (`deleting*`/`confirm*`/`stopping*` state or `*Confirm*`/`AlertDialog` elements), separate detail fetches, live-lookup fallbacks (`rows.find(...) ?? selected`) when only the derived item is rendered, composite ID-only child props, controlled table/picker selection props, and snapshots explicitly resynced or cleared on refresh via `useEffect` (including through `useCallback` or `Map` indexes), render-time state sync, or inside the refresh callback.",
    "Intentional before/after snapshot-diff views (for example, comparing a pinned baseline snapshot side-by-side with live rows) are not automatically distinguished from stale detail panels; suppress with an inline comment explaining why the frozen snapshot is intentional.",
  ],
  examples: [
    {
      id: "derive-selected-by-id",
      title: "Store the selected item ID and derive the live item",
      outcome: "no-match",
      files: [{
        path: "src/orders-view.tsx",
        source: `import { useEffect, useState } from "react";

interface Order {
  readonly id: string;
  readonly customer: string;
  readonly status: "pending" | "confirmed" | "cancelled";
}

export function OrdersView() {
  const [orders, setOrders] = useState<readonly Order[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);

  useEffect(() => {
    async function load() {
      const response = await fetch("/api/orders");
      const data = (await response.json()) as Order[];
      setOrders(data);
    }
    void load();
    const id = setInterval(() => {
      void load();
    }, 5000);
    return () => {
      clearInterval(id);
    };
  }, []);

  const selected = orders.find((order) => order.id === selectedId) ?? null;

  return (
    <div>
      <ul>
        {orders.map((order) => (
          <li key={order.id}>
            <button onClick={() => { setSelectedId(order.id); }} type="button">
              {order.customer}
            </button>
          </li>
        ))}
      </ul>
      {selected !== null ? (
        <section>
          <h3>{selected.customer}</h3>
          <p>{selected.status}</p>
        </section>
      ) : null}
    </div>
  );
}
`,
      }],
      focusPath: "src/orders-view.tsx",
      expectedCount: 0,
      public: true,
    },
    {
      id: "fallback-behind-live-lookup",
      scenarioId: "server-paged",
      title: "Fall back to the snapshot behind a live lookup for server-paged lists",
      outcome: "no-match",
      files: [{
        path: "src/paged-orders-view.tsx",
        source: `import { useEffect, useState } from "react";

interface Order {
  readonly id: string;
  readonly customer: string;
  readonly status: "pending" | "confirmed" | "cancelled";
}

export function PagedOrdersView({ page }: { readonly page: number }) {
  const [orders, setOrders] = useState<readonly Order[]>([]);
  const [selected, setSelected] = useState<Order | null>(null);

  useEffect(() => {
    async function load() {
      const response = await fetch(\`/api/orders?page=\${page}\`);
      const data = (await response.json()) as Order[];
      setOrders(data);
    }
    void load();
    const id = setInterval(() => {
      void load();
    }, 5000);
    return () => {
      clearInterval(id);
    };
  }, [page]);

  const current = selected === null
    ? null
    : (orders.find((order) => order.id === selected.id) ?? selected);

  return (
    <div>
      <ul>
        {orders.map((order) => (
          <li key={order.id}>
            <button onClick={() => { setSelected(order); }} type="button">
              {order.customer}
            </button>
          </li>
        ))}
      </ul>
      {current !== null ? (
        <section>
          <h3>{current.customer}</h3>
          <p>{current.status}</p>
        </section>
      ) : null}
    </div>
  );
}
`,
      }],
      focusPath: "src/paged-orders-view.tsx",
      expectedCount: 0,
      public: true,
    },
    {
      id: "stale-server-paged-snapshot",
      scenarioId: "server-paged",
      title: "Do not render an unsynced snapshot from a server-paged list",
      outcome: "match",
      files: [{
        path: "src/paged-orders-view.tsx",
        source: `import { useEffect, useState } from "react";

interface Order {
  readonly id: string;
  readonly customer: string;
  readonly status: "pending" | "confirmed" | "cancelled";
}

export function PagedOrdersView({ page }: { readonly page: number }) {
  const [orders, setOrders] = useState<readonly Order[]>([]);
  const [selected, setSelected] = useState<Order | null>(null);

  useEffect(() => {
    async function load() {
      const response = await fetch(\`/api/orders?page=\${page}\`);
      const data = (await response.json()) as Order[];
      setOrders(data);
    }
    void load();
    const id = setInterval(() => {
      void load();
    }, 5000);
    return () => {
      clearInterval(id);
    };
  }, [page]);

  return (
    <div>
      <ul>
        {orders.map((order) => (
          <li key={order.id}>
            <button onClick={() => { setSelected(order); }} type="button">
              {order.customer}
            </button>
          </li>
        ))}
      </ul>
      {selected !== null ? (
        <section>
          <h3>{selected.customer}</h3>
          <p>{selected.status}</p>
        </section>
      ) : null}
    </div>
  );
}
`,
      }],
      focusPath: "src/paged-orders-view.tsx",
      expectedCount: 1,
      public: true,
    },
    {
      id: "stale-selected-snapshot",
      title: "Do not render an unsynced snapshot from a polled list",
      outcome: "match",
      files: [{
        path: "src/orders-view.tsx",
        source: `import { useEffect, useState } from "react";

interface Order {
  readonly id: string;
  readonly customer: string;
  readonly status: "pending" | "confirmed" | "cancelled";
}

export function OrdersView() {
  const [orders, setOrders] = useState<readonly Order[]>([]);
  const [selected, setSelected] = useState<Order | null>(null);

  useEffect(() => {
    async function load() {
      const response = await fetch("/api/orders");
      const data = (await response.json()) as Order[];
      setOrders(data);
    }
    void load();
    const id = setInterval(() => {
      void load();
    }, 5000);
    return () => {
      clearInterval(id);
    };
  }, []);

  return (
    <div>
      <ul>
        {orders.map((order) => (
          <li key={order.id}>
            <button onClick={() => { setSelected(order); }} type="button">
              {order.customer}
            </button>
          </li>
        ))}
      </ul>
      {selected !== null ? (
        <section>
          <h3>{selected.customer}</h3>
          <p>{selected.status}</p>
        </section>
      ) : null}
    </div>
  );
}
`,
      }],
      focusPath: "src/orders-view.tsx",
      expectedCount: 1,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
