import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-stale-selected-snapshot.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

ruleTester().run("no-stale-selected-snapshot", rule, {
  valid: [
    {
      name: "stores item ID and derives live item from polled list",
      filename: "src/orders-view.tsx",
      code: `
        import { useEffect, useState } from "react";
        interface Row { id: string; status: string; name: string; }
        export function OrdersView() {
          const [rows, setRows] = useState<Row[]>([]);
          const [selectedId, setSelectedId] = useState<string | null>(null);
          useEffect(() => {
            const load = async () => { setRows(await fetch("/api/rows").then((r) => r.json())); };
            const id = setInterval(load, 5000);
            return () => clearInterval(id);
          }, []);
          const selected = rows.find((r) => r.id === selectedId) ?? null;
          return (
            <div>
              {rows.map((r) => <button key={r.id} onClick={() => setSelectedId(r.id)}>{r.name}</button>)}
              {selected && <section><h3>{selected.name}</h3><p>{selected.status}</p></section>}
            </div>
          );
        }
      `,
    },
    {
      name: "derives live item with snapshot fallback for server-paged list",
      filename: "src/paged-slots.tsx",
      code: `
        import { useEffect, useState } from "react";
        interface Slot { slot_id: string; status: string; center: string; }
        export function PagedSlots() {
          const [data, setData] = useState<{ slots: Slot[] } | null>(null);
          const [selected, setSelected] = useState<Slot | null>(null);
          useEffect(() => {
            const load = async () => { setData(await fetch("/api/slots").then((r) => r.json())); };
            const id = setInterval(load, 5000);
            return () => clearInterval(id);
          }, []);
          const current = selected ? (data?.slots.find((s) => s.slot_id === selected.slot_id) ?? selected) : null;
          return (
            <div>
              {data?.slots.map((s) => (
                <button key={s.slot_id} onClick={() => setSelected(s)} className={selected?.slot_id === s.slot_id ? "active" : ""}>
                  {s.center}
                </button>
              ))}
              {current && <aside><p>{current.status}</p><p>{current.center}</p></aside>}
            </div>
          );
        }
      `,
    },
    {
      name: "ignores static constant list even when component has polling",
      filename: "src/packs-view.tsx",
      code: `
        import { useEffect, useState } from "react";
        interface Pack { id: string; title: string; summary: string; }
        const PACKS: Pack[] = [{ id: "1", title: "Starter", summary: "Basic" }];
        export function PacksView() {
          const [now, setNow] = useState(Date.now());
          const [selected, setSelected] = useState<Pack | null>(null);
          useEffect(() => {
            const id = setInterval(() => setNow(Date.now()), 1000);
            return () => clearInterval(id);
          }, []);
          return (
            <div>
              <span>{now}</span>
              {PACKS.map((p) => <button key={p.id} onClick={() => setSelected(p)}>{p.title}</button>)}
              {selected && <div><h3>{selected.title}</h3><p>{selected.summary}</p></div>}
            </div>
          );
        }
      `,
    },
    {
      name: "ignores unrelated clock setInterval alongside one-time fetch list",
      filename: "src/clock-and-list.tsx",
      code: `
        import { useEffect, useState } from "react";
        interface Item { id: string; title: string; status: string; }
        export function ClockAndList() {
          const [items, setItems] = useState<Item[]>([]);
          const [clock, setClock] = useState(0);
          const [selected, setSelected] = useState<Item | null>(null);
          useEffect(() => {
            fetch("/api/items").then((r) => r.json()).then(setItems);
          }, []);
          useEffect(() => {
            const id = setInterval(() => setClock(Date.now()), 1000);
            return () => clearInterval(id);
          }, []);
          return (
            <div>
              <span>{clock}</span>
              {items.map((item) => <button key={item.id} onClick={() => setSelected(item)}>{item.title}</button>)}
              {selected && <div><h3>{selected.title}</h3><p>{selected.status}</p></div>}
            </div>
          );
        }
      `,
    },
    {
      name: "ignores separate detail fetch when row click fetches full record",
      filename: "src/chat-logs.tsx",
      code: `
        import { useEffect, useState } from "react";
        interface Summary { session_id: string; name: string; }
        interface Detail { session_id: string; name: string; messages: string[]; }
        export function ChatLogsView() {
          const [sessions, setSessions] = useState<Summary[]>([]);
          const [selected, setSelected] = useState<Detail | null>(null);
          async function load() {
            const r = await fetch("/api/sessions");
            setSessions(await r.json());
          }
          async function openSession(id: string) {
            const r = await fetch("/api/sessions?id=" + id);
            setSelected(await r.json());
          }
          useEffect(() => {
            void load();
            const id = setInterval(load, 8000);
            return () => clearInterval(id);
          }, []);
          return (
            <div>
              {sessions.map((s) => <button key={s.session_id} onClick={() => openSession(s.session_id)}>{s.name}</button>)}
              {selected && <div><h3>{selected.name}</h3><p>{selected.session_id}</p></div>}
            </div>
          );
        }
      `,
    },
    {
      name: "ignores edit form seed state named editing",
      filename: "src/edit-view.tsx",
      code: `
        import { useEffect, useState } from "react";
        interface Campaign { id: string; name: string; status: string; }
        export function CampaignsView() {
          const [rows, setRows] = useState<Campaign[]>([]);
          const [editing, setEditing] = useState<Campaign | null>(null);
          useEffect(() => {
            const load = async () => setRows(await fetch("/api/campaigns").then((r) => r.json()));
            const id = setInterval(load, 5000);
            return () => clearInterval(id);
          }, []);
          return (
            <div>
              {rows.map((r) => <button key={r.id} onClick={() => setEditing(r)}>{r.name}</button>)}
              {editing && <div><h3>{editing.name}</h3><p>{editing.status}</p></div>}
            </div>
          );
        }
      `,
    },
    {
      name: "ignores wizard seed passed via initialCampaign prop or Form component",
      filename: "src/wizard-seed.tsx",
      code: `
        import { usePoll } from "./use-poll";
        import { useState } from "react";
        interface Campaign { id: string; name: string; status: string; }
        declare function CampaignWizard(props: { initialCampaign: Campaign; onClose: () => void }): JSX.Element;
        declare function EditCampaignForm(props: { campaign: Campaign }): JSX.Element;
        export function CampaignsView() {
          const { data } = usePoll("/api/campaigns", 5000);
          const [picked, setPicked] = useState<Campaign | null>(null);
          const [target, setTarget] = useState<Campaign | null>(null);
          const rows: Campaign[] = data?.campaigns ?? [];
          return (
            <div>
              {rows.map((r) => (
                <div key={r.id}>
                  <button onClick={() => setPicked(r)}>Wizard</button>
                  <button onClick={() => setTarget(r)}>Form</button>
                </div>
              ))}
              {picked && <CampaignWizard initialCampaign={picked} onClose={() => setPicked(null)} />}
              {target && <EditCampaignForm campaign={target} />}
            </div>
          );
        }
      `,
    },
    {
      name: "ignores delete/confirm dialogs by state name or ConfirmDialog/AlertDialog wrapper",
      filename: "src/confirm-delete.tsx",
      code: `
        import { usePoll } from "./use-poll";
        import { useState } from "react";
        interface User { id: string; name: string; email: string; }
        declare function ConfirmDialog(props: { open: boolean; children: React.ReactNode }): JSX.Element;
        declare function AlertDialog(props: { open: boolean; children: React.ReactNode }): JSX.Element;
        export function UsersView() {
          const { data } = usePoll("/api/users", 5000);
          const [deleting, setDeleting] = useState<User | null>(null);
          const [pending, setPending] = useState<User | null>(null);
          const [alertTarget, setAlertTarget] = useState<User | null>(null);
          const users: User[] = data?.users ?? [];
          return (
            <div>
              {users.map((u) => (
                <div key={u.id}>
                  <button onClick={() => setDeleting(u)}>Delete</button>
                  <button onClick={() => setPending(u)}>Confirm</button>
                  <button onClick={() => setAlertTarget(u)}>Alert</button>
                </div>
              ))}
              {deleting && <div><p>{deleting.name}</p><p>{deleting.email}</p></div>}
              <ConfirmDialog open={pending !== null}>
                {pending && <p>Delete {pending.name} ({pending.email})?</p>}
              </ConfirmDialog>
              <AlertDialog open={alertTarget !== null}>
                {alertTarget && <p>Stop {alertTarget.name} ({alertTarget.email})?</p>}
              </AlertDialog>
            </div>
          );
        }
      `,
    },
    {
      name: "ignores snapshot synced via useEffect depending on refreshed list",
      filename: "src/synced-effect.tsx",
      code: `
        import { useEffect, useState } from "react";
        interface Order { id: string; status: string; customer: string; }
        export function SyncedEffectView() {
          const [orders, setOrders] = useState<Order[]>([]);
          const [selected, setSelected] = useState<Order | null>(null);
          useEffect(() => {
            const load = async () => setOrders(await fetch("/api/orders").then((r) => r.json()));
            const id = setInterval(load, 4000);
            return () => clearInterval(id);
          }, []);
          useEffect(() => {
            setSelected((prev) => (prev ? orders.find((o) => o.id === prev.id) ?? prev : null));
          }, [orders]);
          return (
            <div>
              {orders.map((o) => <button key={o.id} onClick={() => setSelected(o)}>{o.customer}</button>)}
              {selected && <div><h3>{selected.customer}</h3><p>{selected.status}</p></div>}
            </div>
          );
        }
      `,
    },
    {
      name: "ignores snapshot synced inside refresh callback itself",
      filename: "src/synced-in-load.tsx",
      code: `
        import { useEffect, useState } from "react";
        interface Order { id: string; status: string; customer: string; }
        export function SyncedLoadView() {
          const [orders, setOrders] = useState<Order[]>([]);
          const [selected, setSelected] = useState<Order | null>(null);
          useEffect(() => {
            async function load() {
              const next: Order[] = await fetch("/api/orders").then((r) => r.json());
              setOrders(next);
              setSelected((prev) => (prev ? next.find((o) => o.id === prev.id) ?? prev : null));
            }
            const id = setInterval(load, 4000);
            return () => clearInterval(id);
          }, []);
          return (
            <div>
              {orders.map((o) => <button key={o.id} onClick={() => setSelected(o)}>{o.customer}</button>)}
              {selected && <div><h3>{selected.customer}</h3><p>{selected.status}</p></div>}
            </div>
          );
        }
      `,
    },
    {
      name: "ignores useQuery with disabled refetchInterval",
      filename: "src/query-disabled.tsx",
      code: `
        import { useQuery } from "@tanstack/react-query";
        import { useState } from "react";
        interface Row { id: string; name: string; status: string; }
        export function QueryDisabledView() {
          const { data = [] } = useQuery<Row[]>({ queryKey: ["rows"], queryFn: () => fetch("/api/rows").then((r) => r.json()), refetchInterval: false });
          const [selected, setSelected] = useState<Row | null>(null);
          return (
            <div>
              {data.map((r) => <button key={r.id} onClick={() => setSelected(r)}>{r.name}</button>)}
              {selected && <div><h3>{selected.name}</h3><p>{selected.status}</p></div>}
            </div>
          );
        }
      `,
    },
    {
      name: "ignores test files",
      filename: "src/orders-view.test.tsx",
      code: `
        import { useEffect, useState } from "react";
        interface Order { id: string; status: string; customer: string; }
        export function OrdersView() {
          const [orders, setOrders] = useState<Order[]>([]);
          const [selected, setSelected] = useState<Order | null>(null);
          useEffect(() => {
            const load = async () => setOrders(await fetch("/api/orders").then((r) => r.json()));
            const id = setInterval(load, 4000);
            return () => clearInterval(id);
          }, []);
          return (
            <div>
              {orders.map((o) => <button key={o.id} onClick={() => setSelected(o)}>{o.customer}</button>)}
              {selected && <div><h3>{selected.customer}</h3><p>{selected.status}</p></div>}
            </div>
          );
        }
      `,
    },
    {
      name: "ignores state only used for single ID comparison without detail rendering",
      filename: "src/highlight-only.tsx",
      code: `
        import { usePoll } from "./use-poll";
        import { useState } from "react";
        interface Row { id: string; name: string; }
        export function HighlightOnly() {
          const { data } = usePoll("/api/rows", 5000);
          const [selected, setSelected] = useState<Row | null>(null);
          const rows: Row[] = data?.rows ?? [];
          return (
            <ul>
              {rows.map((r) => (
                <li key={r.id} className={selected?.id === r.id ? "active" : ""} onClick={() => setSelected(r)}>
                  {r.name}
                </li>
              ))}
            </ul>
          );
        }
      `,
    },
    {
      name: "does not crash on recursive local collection helper",
      filename: "src/recursive-helper.tsx",
      code: `
        import { useEffect, useState } from "react";
        interface Row { id: string; name: string; }
        export function RecursiveView() {
          const [rows, setRows] = useState<Row[]>([]);
          const [selected, setSelected] = useState<Row | null>(null);
          useEffect(() => {
            const load = async () => setRows(await fetch("/api/rows").then((r) => r.json()));
            const id = setInterval(load, 5000);
            return () => clearInterval(id);
          }, []);
          function collect(depth: number): Row[] {
            return depth > 0 ? collect(depth - 1) : rows;
          }
          const list = collect(0);
          return (
            <div>
              {list.map((r) => <button key={r.id} onClick={() => setSelected(r)}>{r.name}</button>)}
              {selected && <p>{selected.id}</p>}
            </div>
          );
        }
      `,
    },
    {
      name: "does not taint static RHS of logical && with polled LHS",
      filename: "src/logical-and-static.tsx",
      code: `
        import { useState } from "react";
        import { usePoll } from "./use-poll";
        interface Guide { id: string; title: string; body: string; }
        const STATIC_GUIDES: Guide[] = [{ id: "1", title: "Intro", body: "Text" }];
        export function GuidesView() {
          const { data: health } = usePoll("/api/health", 5000);
          const [selected, setSelected] = useState<Guide | null>(null);
          const visible = health && STATIC_GUIDES;
          return (
            <div>
              {(visible ?? []).map((g) => <button key={g.id} onClick={() => setSelected(g)}>{g.title}</button>)}
              {selected && <aside><h3>{selected.title}</h3><p>{selected.body}</p></aside>}
            </div>
          );
        }
      `,
    },
    {
      name: "ignores destructuring inside non-render event handler",
      filename: "src/destructure-in-handler.tsx",
      code: `
        import { useEffect, useState } from "react";
        interface Order { id: string; customer: string; status: string; }
        declare function logAudit(id: string, status: string, customer: string): Promise<void>;
        export function AuditOrdersView() {
          const [orders, setOrders] = useState<Order[]>([]);
          const [selected, setSelected] = useState<Order | null>(null);
          useEffect(() => {
            const load = async () => setOrders(await fetch("/api/orders").then((r) => r.json()));
            const id = setInterval(load, 5000);
            return () => clearInterval(id);
          }, []);
          async function handleExport() {
            if (!selected) return;
            const { id, status, customer } = selected;
            await logAudit(id, status, customer);
          }
          return (
            <div>
              {orders.map((o) => <button key={o.id} onClick={() => setSelected(o)}>{o.customer}</button>)}
              <button onClick={() => void handleExport()}>Export</button>
            </div>
          );
        }
      `,
    },
    {
      name: "ignores composite ID-only props passed to self-fetching child",
      filename: "src/composite-id-props.tsx",
      code: `
        import { useEffect, useState } from "react";
        interface Slot { slotId: string; clinicId: string; time: string; }
        declare function LiveSlotDetail(props: { clinicId: string; slotId: string }): JSX.Element;
        export function CompositeIdView() {
          const [slots, setSlots] = useState<Slot[]>([]);
          const [selected, setSelected] = useState<Slot | null>(null);
          useEffect(() => {
            const load = async () => setSlots(await fetch("/api/slots").then((r) => r.json()));
            const id = setInterval(load, 5000);
            return () => clearInterval(id);
          }, []);
          return (
            <div>
              {slots.map((s) => <button key={s.slotId} onClick={() => setSelected(s)}>{s.time}</button>)}
              {selected && <LiveSlotDetail clinicId={selected.clinicId} slotId={selected.slotId} />}
            </div>
          );
        }
      `,
    },
    {
      name: "ignores snapshot synced via Map index or useCallback effect",
      filename: "src/synced-map-and-callback.tsx",
      code: `
        import { useCallback, useEffect, useMemo, useState } from "react";
        interface Ticket { id: string; title: string; status: string; }
        export function SyncedMapCallbackView() {
          const [rows, setRows] = useState<Ticket[]>([]);
          const [selA, setSelA] = useState<Ticket | null>(null);
          const [selB, setSelB] = useState<Ticket | null>(null);
          useEffect(() => {
            const load = async () => setRows(await fetch("/api/tickets").then((r) => r.json()));
            const id = setInterval(load, 5000);
            return () => clearInterval(id);
          }, []);
          const byId = useMemo(() => new Map(rows.map((r) => [r.id, r])), [rows]);
          useEffect(() => {
            setSelA((prev) => (prev ? byId.get(prev.id) ?? null : null));
          }, [byId]);
          const syncB = useCallback(() => {
            if (!selB) return;
            const fresh = rows.find((r) => r.id === selB.id);
            if (fresh && fresh !== selB) setSelB(fresh);
          }, [rows, selB]);
          useEffect(() => { syncB(); }, [syncB]);
          return (
            <div>
              {rows.map((r) => (
                <div key={r.id}>
                  <button onClick={() => setSelA(r)}>{r.title}</button>
                  <button onClick={() => setSelB(r)}>{r.status}</button>
                </div>
              ))}
              {selA && <aside><h3>{selA.title}</h3><p>{selA.status}</p></aside>}
              {selB && <aside><h3>{selB.title}</h3><p>{selB.status}</p></aside>}
            </div>
          );
        }
      `,
    },
    {
      name: "ignores edit seed wrapped in fallback expression",
      filename: "src/edit-seed-fallback.tsx",
      code: `
        import { useEffect, useState } from "react";
        interface Order { id: string; customer: string; status: string; }
        const EMPTY: Order = { id: "", customer: "", status: "draft" };
        declare function OrderForm(props: { initialValues: Order }): JSX.Element;
        export function EditSeedFallbackView() {
          const [orders, setOrders] = useState<Order[]>([]);
          const [active, setActive] = useState<Order | null>(null);
          useEffect(() => {
            const load = async () => setOrders(await fetch("/api/orders").then((r) => r.json()));
            const id = setInterval(load, 5000);
            return () => clearInterval(id);
          }, []);
          return (
            <div>
              {orders.map((o) => <button key={o.id} onClick={() => setActive(o)}>{o.customer}</button>)}
              {active && <div><h3>{active.customer}</h3><p>{active.status}</p><OrderForm initialValues={active ?? EMPTY} /></div>}
            </div>
          );
        }
      `,
    },
    {
      name: "ignores unrelated sibling live prop on multi-list component",
      filename: "src/unrelated-sibling-prop.tsx",
      code: `
        import { useState } from "react";
        import { usePoll } from "./use-poll";
        interface Metric { id: string; value: number; }
        interface Pack { id: string; name: string; tier: string; }
        const STATIC_PACKS: Pack[] = [{ id: "1", name: "Pro", tier: "business" }];
        declare function SplitWorkspace(props: { liveMetrics: Metric[]; packs: Pack[]; onOpenPack: (p: Pack) => void }): JSX.Element;
        export function SplitView() {
          const { data: metrics } = usePoll("/api/metrics", 5000);
          const [selectedPack, setSelectedPack] = useState<Pack | null>(null);
          return (
            <div>
              <SplitWorkspace liveMetrics={metrics ?? []} packs={STATIC_PACKS} onOpenPack={(p) => setSelectedPack(p)} />
              {selectedPack && <aside><h3>{selectedPack.name}</h3><p>{selectedPack.tier}</p></aside>}
            </div>
          );
        }
      `,
    },
    {
      name: "ignores useQuery disabled by enabled: false or callback returning false",
      filename: "src/query-disabled-variants.tsx",
      code: `
        import { useQuery } from "@tanstack/react-query";
        import { useState } from "react";
        interface Order { id: string; customer: string; status: string; }
        export function DisabledVariants() {
          const { data: a = [] } = useQuery<Order[]>({ queryKey: ["a"], queryFn: () => fetch("/api/a").then((r) => r.json()), enabled: false, refetchInterval: 5000 });
          const { data: b = [] } = useQuery<Order[]>({ queryKey: ["b"], queryFn: () => fetch("/api/b").then((r) => r.json()), refetchInterval: () => false });
          const [selA, setSelA] = useState<Order | null>(null);
          const [selB, setSelB] = useState<Order | null>(null);
          return (
            <div>
              {a.map((o) => <button key={o.id} onClick={() => setSelA(o)}>{o.customer}</button>)}
              {b.map((o) => <button key={o.id} onClick={() => setSelB(o)}>{o.customer}</button>)}
              {selA && <aside><h3>{selA.customer}</h3><p>{selA.status}</p></aside>}
              {selB && <aside><h3>{selB.customer}</h3><p>{selB.status}</p></aside>}
            </div>
          );
        }
      `,
    },
    {
      name: "ignores one-shot fetch with retry-backoff setTimeout inside catch",
      filename: "src/retry-backoff-catch.tsx",
      code: `
        import { useEffect, useState } from "react";
        interface Item { id: string; name: string; category: string; }
        export function RetryBackoffView() {
          const [items, setItems] = useState<Item[]>([]);
          const [selected, setSelected] = useState<Item | null>(null);
          useEffect(() => {
            let timer: ReturnType<typeof setTimeout> | undefined;
            async function load(attempt = 0) {
              try {
                const res = await fetch("/api/items");
                setItems(await res.json());
              } catch {
                if (attempt < 3) timer = setTimeout(() => { void load(attempt + 1); }, 1000);
              }
            }
            void load();
            return () => { if (timer !== undefined) clearTimeout(timer); };
          }, []);
          return (
            <div>
              {items.map((item) => <button key={item.id} onClick={() => setSelected(item)}>{item.name}</button>)}
              {selected && <aside><h3>{selected.name}</h3><p>{selected.category}</p></aside>}
            </div>
          );
        }
      `,
    },
    {
      name: "ignores composite Map key live-lookup fallback",
      filename: "src/composite-map-fallback.tsx",
      code: `
        import { useEffect, useMemo, useState } from "react";
        interface Slot { clinic: string; startAt: string; status: string; }
        export function CompositeMapFallback() {
          const [rows, setRows] = useState<Slot[]>([]);
          const [selected, setSelected] = useState<Slot | null>(null);
          useEffect(() => {
            const load = async () => setRows(await fetch("/api/slots").then((r) => r.json()));
            const id = setInterval(load, 5000);
            return () => clearInterval(id);
          }, []);
          const byKey = useMemo(() => new Map(rows.map((r) => [\`\${r.clinic}:\${r.startAt}\`, r])), [rows]);
          const liveRow = selected ? (byKey.get(\`\${selected.clinic}:\${selected.startAt}\`) ?? selected) : null;
          return (
            <div>
              {rows.map((s) => <button key={s.startAt} onClick={() => setSelected(s)}>{s.clinic}</button>)}
              {liveRow && <aside><h3>{liveRow.clinic}</h3><p>{liveRow.status}</p></aside>}
            </div>
          );
        }
      `,
    },
    {
      name: "ignores controlled table and combobox passing selected back with selection callback",
      filename: "src/controlled-picker.tsx",
      code: `
        import { useEffect, useState } from "react";
        interface Option { id: string; label: string; group: string; }
        declare function Combobox(props: { items: Option[]; value: Option | null; onSelect: (o: Option) => void }): JSX.Element;
        declare function OrdersTable(props: { rows: Option[]; selected: Option | null; onSelect: (o: Option) => void }): JSX.Element;
        declare function OptionDetail(props: { option: Option }): JSX.Element;
        export function ControlledPickerView() {
          const [items, setItems] = useState<Option[]>([]);
          const [selected, setSelected] = useState<Option | null>(null);
          useEffect(() => {
            const load = async () => setItems(await fetch("/api/options").then((r) => r.json()));
            const id = setInterval(load, 5000);
            return () => clearInterval(id);
          }, []);
          const current = selected ? (items.find((o) => o.id === selected.id) ?? selected) : null;
          return (
            <div>
              <Combobox items={items} value={selected} onSelect={setSelected} />
              <OrdersTable rows={items} selected={selected} onSelect={setSelected} />
              {current && <OptionDetail option={current} />}
            </div>
          );
        }
      `,
    },
    {
      name: "ignores branded primitive ID state and ID-like child props",
      filename: "src/branded-id.tsx",
      code: `
        import { useEffect, useState } from "react";
        type OrderId = string & { readonly __brand: "OrderId" };
        declare function OrderDetailPanel(props: { orderId: OrderId }): JSX.Element;
        export function BrandedIdView() {
          const [ids, setIds] = useState<OrderId[]>([]);
          const [selectedId, setSelectedId] = useState<OrderId | null>(null);
          useEffect(() => {
            const load = async () => setIds(await fetch("/api/order-ids").then((r) => r.json()));
            const id = setInterval(load, 5000);
            return () => clearInterval(id);
          }, []);
          return (
            <div>
              {ids.map((oid) => <button key={oid} onClick={() => setSelectedId(oid)}>{oid}</button>)}
              {selectedId && <OrderDetailPanel orderId={selectedId} />}
            </div>
          );
        }
      `,
    },
    {
      name: "ignores composite-key highlighting in className and precomputed key used only in className",
      filename: "src/composite-key-classname.tsx",
      code: `
        import { useEffect, useMemo, useState } from "react";
        interface Slot { clinic: string; startAt: string; status: string; }
        export function CompositeKeyClassNameView() {
          const [slots, setSlots] = useState<Slot[]>([]);
          const [selected, setSelected] = useState<Slot | null>(null);
          useEffect(() => {
            const load = async () => setSlots(await fetch("/api/slots").then((r) => r.json()));
            const id = setInterval(load, 5000);
            return () => clearInterval(id);
          }, []);
          const byKey = useMemo(() => new Map(slots.map((s) => [\`\${s.clinic}:\${s.startAt}\`, s])), [slots]);
          const selectedKey = selected ? \`\${selected.clinic}:\${selected.startAt}\` : null;
          const live = selectedKey ? (byKey.get(selectedKey) ?? selected) : null;
          return (
            <div>
              {slots.map((s) => (
                <button
                  key={\`\${s.clinic}:\${s.startAt}\`}
                  className={selectedKey === \`\${s.clinic}:\${s.startAt}\` && selected?.clinic === s.clinic ? "active" : ""}
                  onClick={() => setSelected(s)}
                >
                  {s.clinic}
                </button>
              ))}
              {live && <aside><h3>{live.clinic}</h3><p>{live.status}</p></aside>}
            </div>
          );
        }
      `,
    },
    {
      name: "ignores reassigned let live lookup, render-time sync, clear-on-refresh effect, HTTP retry setTimeout, and mismatched single-prop callback",
      filename: "src/reassigned-sync-and-retry.tsx",
      code: `
        import { useEffect, useState } from "react";
        import { usePoll } from "./use-poll";
        interface Order { id: string; customer: string; status: string; }
        interface Preset { id: string; label: string; description: string; }
        declare function NavHeader(props: { liveMetrics: Order[] | null; onSelectPreset: (p: Preset) => void }): JSX.Element;
        export function ReassignedAndSyncedView() {
          const { data: metrics } = usePoll("/api/metrics", 5000);
          const [orders, setOrders] = useState<Order[]>([]);
          const [prevOrders, setPrevOrders] = useState<Order[]>(orders);
          const [selLet, setSelLet] = useState<Order | null>(null);
          const [selRenderSync, setSelRenderSync] = useState<Order | null>(null);
          const [selClear, setSelClear] = useState<Order | null>(null);
          const [preset, setPreset] = useState<Preset | null>(null);
          useEffect(() => {
            const load = async () => setOrders(await fetch("/api/orders").then((r) => r.json()));
            const id = setInterval(load, 5000);
            return () => clearInterval(id);
          }, []);
          if (orders !== prevOrders) {
            setPrevOrders(orders);
            if (selRenderSync) setSelRenderSync(orders.find((o) => o.id === selRenderSync.id) ?? null);
          }
          useEffect(() => { setSelClear(null); }, [orders]);
          let current = selLet;
          if (selLet) current = orders.find((o) => o.id === selLet.id) ?? selLet;
          return (
            <div>
              <NavHeader liveMetrics={metrics} onSelectPreset={setPreset} />
              {orders.map((o) => (
                <div key={o.id}>
                  <button onClick={() => setSelLet(o)}>A</button>
                  <button onClick={() => setSelRenderSync(o)}>B</button>
                  <button onClick={() => setSelClear(o)}>C</button>
                </div>
              ))}
              {current && <aside><h3>{current.customer}</h3><p>{current.status}</p></aside>}
              {selRenderSync && <aside><h3>{selRenderSync.customer}</h3><p>{selRenderSync.status}</p></aside>}
              {selClear && <aside><h3>{selClear.customer}</h3><p>{selClear.status}</p></aside>}
              {preset && <aside><h3>{preset.label}</h3><p>{preset.description}</p></aside>}
            </div>
          );
        }
        export function HttpStatusRetryView() {
          const [items, setItems] = useState<Order[]>([]);
          const [selected, setSelected] = useState<Order | null>(null);
          useEffect(() => {
            let timer: ReturnType<typeof setTimeout> | undefined;
            async function load(attempt = 0) {
              const res = await fetch("/api/items");
              if (!res.ok) {
                if (attempt < 3) timer = setTimeout(() => { void load(attempt + 1); }, 1000);
                return;
              }
              setItems(await res.json());
            }
            void load();
            return () => { if (timer !== undefined) clearTimeout(timer); };
          }, []);
          return (
            <div>
              {items.map((item) => <button key={item.id} onClick={() => setSelected(item)}>{item.customer}</button>)}
              {selected && <aside><h3>{selected.customer}</h3><p>{selected.status}</p></aside>}
            </div>
          );
        }
      `,
    },
  ],
  invalid: [
    {
      name: "reports usePoll snapshot rendered in detail modal",
      filename: "src/reservations-view.tsx",
      code: `
        import { useState } from "react";
        import { usePoll } from "./use-poll";
        interface Reservation { id: string; customer: string; status: string; price: number; }
        export function ReservationsView() {
          const { data } = usePoll("/api/reservations", 5000);
          const [open, setOpen] = useState<Reservation | null>(null);
          const all: Reservation[] = data?.reservations ?? [];
          const rows = all.filter((r) => r.status !== "archived");
          return (
            <div>
              {rows.map((res) => (
                <button key={res.id} onClick={() => setOpen(res)}>{res.customer}</button>
              ))}
              {open && (
                <section>
                  <h3>{open.id}</h3>
                  <p>{open.customer}</p>
                  <p>{open.status}</p>
                </section>
              )}
            </div>
          );
        }
      `,
      errors: [{ messageId: "noStaleSelectedSnapshot", data: { state: "open", source: "data", mechanism: "`usePoll`" } }],
    },
    {
      name: "reports setInterval + useMemo transformed list snapshot",
      filename: "src/tickets-view.tsx",
      code: `
        import { useEffect, useMemo, useState } from "react";
        interface Raw { id: string; status: string; desc: string; }
        interface Ticket { id: string; status: string; description: string; }
        const toTicket = (r: Raw): Ticket => ({ id: r.id, status: r.status, description: r.desc });
        export function TicketsPage() {
          const [selected, setSelected] = useState<Ticket | null>(null);
          const [raw, setRaw] = useState<Raw[]>([]);
          useEffect(() => {
            const id = setInterval(() => {
              fetch("/api/tickets").then((r) => r.json()).then(setRaw);
            }, 15000);
            return () => clearInterval(id);
          }, []);
          const tickets = useMemo(() => raw.map(toTicket), [raw]);
          return (
            <div>
              {tickets.map((tt) => <div key={tt.id} onClick={() => setSelected(tt)}>{tt.id}</div>)}
              {selected && <aside><h3>{selected.status}</h3><p>{selected.description}</p></aside>}
            </div>
          );
        }
      `,
      errors: [{ messageId: "noStaleSelectedSnapshot", data: { state: "selected", source: "raw", mechanism: "`setInterval`" } }],
    },
    {
      name: "reports setInterval(load) with chained slice/reverse/filter and local renderTable helper",
      filename: "src/appointments-view.tsx",
      code: `
        import { useEffect, useMemo, useState } from "react";
        interface Appt { id: string; user: string; status: string; }
        export function AppointmentsView() {
          const [appts, setAppts] = useState<Appt[]>([]);
          const [selected, setSelected] = useState<Appt | null>(null);
          useEffect(() => {
            void load();
            const id = setInterval(load, 4000);
            return () => clearInterval(id);
          }, []);
          async function load() {
            const d = await fetch("/api/appts").then((r) => r.json());
            setAppts(d.appointments ?? []);
          }
          const filtered = useMemo(() => appts.filter((a) => a.status !== ""), [appts]);
          return (
            <div>
              {(() => {
                const confirmed = filtered.slice().reverse().filter((a) => a.status === "confirmed");
                const renderTable = (rows: Appt[]) => (
                  <div>{rows.map((a) => <button key={a.id} onClick={() => setSelected(a)}>{a.user}</button>)}</div>
                );
                return renderTable(confirmed);
              })()}
              {selected && <aside><p>{selected.user}</p><p>{selected.status}</p></aside>}
            </div>
          );
        }
      `,
      errors: [{ messageId: "noStaleSelectedSnapshot", data: { state: "selected", source: "appts", mechanism: "`setInterval`" } }],
    },
    {
      name: "reports setInterval(load) on object wrapper data.slots.map",
      filename: "src/slots-view.tsx",
      code: `
        import { useEffect, useState } from "react";
        interface Slot { slot_id: string; status: string; center: string; }
        export function SlotsView() {
          const [data, setData] = useState<{ slots: Slot[] } | null>(null);
          const [selected, setSelected] = useState<Slot | null>(null);
          useEffect(() => {
            async function load() {
              const d = await fetch("/api/slots").then((r) => r.json());
              setData(d);
            }
            const id = setInterval(load, 5000);
            return () => clearInterval(id);
          }, []);
          return (
            <div>
              {data?.slots.map((s) => <button key={s.slot_id} onClick={() => setSelected(s)}>{s.center}</button>)}
              {selected && <div><p>{selected.status}</p><p>{selected.center}</p></div>}
            </div>
          );
        }
      `,
      errors: [{ messageId: "noStaleSelectedSnapshot", data: { state: "selected", source: "data", mechanism: "`setInterval`" } }],
    },
    {
      name: "reports useInterval polling snapshot",
      filename: "src/interval-hook.tsx",
      code: `
        import { useState } from "react";
        declare function useInterval(fn: () => void, ms: number): void;
        interface Job { id: string; title: string; state: string; }
        export function JobsView() {
          const [jobs, setJobs] = useState<Job[]>([]);
          const [active, setActive] = useState<Job | undefined>();
          useInterval(() => {
            fetch("/api/jobs").then((r) => r.json()).then(setJobs);
          }, 5000);
          return (
            <div>
              {jobs.map((job) => <button key={job.id} onClick={() => setActive(job)}>{job.title}</button>)}
              {active && <section><h4>{active.title}</h4><span>{active.state}</span></section>}
            </div>
          );
        }
      `,
      errors: [{ messageId: "noStaleSelectedSnapshot", data: { state: "active", source: "jobs", mechanism: "`useInterval`" } }],
    },
    {
      name: "reports useQuery with refetchInterval and onSelect table callback",
      filename: "src/query-view.tsx",
      code: `
        import { useQuery } from "@tanstack/react-query";
        import { useState } from "react";
        interface Order { id: string; customer: string; status: string; }
        declare function OrdersTable(props: { rows: Order[]; onSelect: (o: Order) => void }): JSX.Element;
        declare function OrderDetailDrawer(props: { order: Order; onClose: () => void }): JSX.Element;
        export function QueryOrdersView() {
          const { data = [] } = useQuery<Order[]>({
            queryKey: ["orders"],
            queryFn: () => fetch("/api/orders").then((r) => r.json()),
            refetchInterval: 5000,
          });
          const [selected, setSelected] = useState<Order | null>(null);
          return (
            <div>
              <OrdersTable rows={data} onSelect={setSelected} />
              {selected && <OrderDetailDrawer order={selected} onClose={() => setSelected(null)} />}
            </div>
          );
        }
      `,
      errors: [{ messageId: "noStaleSelectedSnapshot", data: { state: "selected", source: "data", mechanism: "`useQuery` (`refetchInterval`)" } }],
    },
    {
      name: "reports useSWR with refreshInterval and indexed selection",
      filename: "src/swr-view.tsx",
      code: `
        import useSWR from "swr";
        import { useState } from "react";
        interface Ticket { id: string; subject: string; status: string; }
        export function SwrTicketsView() {
          const { data } = useSWR<Ticket[]>("/api/tickets", { refreshInterval: 5000 });
          const [selected, setSelected] = useState<Ticket | null>(null);
          const rows = data ?? [];
          return (
            <div>
              <button onClick={() => setSelected(rows[0] ?? null)}>First</button>
              {selected && <div><h3>{selected.subject}</h3><p>{selected.status}</p></div>}
            </div>
          );
        }
      `,
      errors: [{ messageId: "noStaleSelectedSnapshot", data: { state: "selected", source: "data", mechanism: "`useSWR` (`refreshInterval`)" } }],
    },
    {
      name: "reports EventSource stream snapshot selected via .find()",
      filename: "src/sse-view.tsx",
      code: `
        import { useEffect, useState } from "react";
        interface Alert { id: string; severity: string; message: string; }
        export function AlertsView() {
          const [alerts, setAlerts] = useState<Alert[]>([]);
          const [selected, setSelected] = useState<Alert | null>(null);
          useEffect(() => {
            const es = new EventSource("/api/alerts/stream");
            es.onmessage = (e) => { setAlerts(JSON.parse(e.data)); };
            return () => es.close();
          }, []);
          const pick = (id: string) => {
            const found = alerts.find((a) => a.id === id);
            if (found) setSelected(found);
          };
          return (
            <div>
              {alerts.map((a) => <button key={a.id} onClick={() => pick(a.id)}>{a.message}</button>)}
              {selected && <aside><strong>{selected.severity}</strong><p>{selected.message}</p></aside>}
            </div>
          );
        }
      `,
      errors: [{ messageId: "noStaleSelectedSnapshot", data: { state: "selected", source: "alerts", mechanism: "`EventSource`" } }],
    },
    {
      name: "reports WebSocket stream snapshot",
      filename: "src/ws-view.tsx",
      code: `
        import { useEffect, useState } from "react";
        interface Call { id: string; caller: string; status: string; }
        export function LiveCallsView() {
          const [calls, setCalls] = useState<Call[]>([]);
          const [selected, setSelected] = useState<Call | null>(null);
          useEffect(() => {
            const ws = new WebSocket("wss://example.com/calls");
            ws.addEventListener("message", (event) => {
              setCalls(JSON.parse(event.data));
            });
            return () => ws.close();
          }, []);
          return (
            <div>
              {calls.map((c) => <button key={c.id} onClick={() => setSelected(c)}>{c.caller}</button>)}
              {selected && <div><h3>{selected.caller}</h3><p>{selected.status}</p></div>}
            </div>
          );
        }
      `,
      errors: [{ messageId: "noStaleSelectedSnapshot", data: { state: "selected", source: "calls", mechanism: "`WebSocket`" } }],
    },
    {
      name: "reports useDeferredValue over useQuery refetchInterval",
      filename: "src/deferred-query.tsx",
      code: `
        import { useQuery } from "@tanstack/react-query";
        import { useDeferredValue, useState } from "react";
        interface Order { id: string; customer: string; status: string; }
        export function DeferredOrders() {
          const { data } = useQuery<Order[]>({ queryKey: ["orders"], queryFn: () => fetch("/api/orders").then((r) => r.json()), refetchInterval: 5000 });
          const [selected, setSelected] = useState<Order | null>(null);
          const deferred = useDeferredValue(data ?? []);
          return (
            <div>
              {deferred.map((o) => <button key={o.id} onClick={() => setSelected(o)}>{o.customer}</button>)}
              {selected && <aside><h3>{selected.customer}</h3><p>{selected.status}</p></aside>}
            </div>
          );
        }
      `,
      errors: [{ messageId: "noStaleSelectedSnapshot", data: { state: "selected", source: "data", mechanism: "`useQuery` (`refetchInterval`)" } }],
    },
    {
      name: "reports recursive setTimeout polling loop",
      filename: "src/recursive-timeout.tsx",
      code: `
        import { useEffect, useState } from "react";
        interface Slot { id: string; clinic: string; status: string; }
        export function RecursiveTimeoutSlots() {
          const [slots, setSlots] = useState<Slot[]>([]);
          const [selected, setSelected] = useState<Slot | null>(null);
          useEffect(() => {
            let timer: ReturnType<typeof setTimeout>;
            async function poll() {
              const next: Slot[] = await fetch("/api/slots").then((r) => r.json());
              setSlots(next);
              timer = setTimeout(() => { void poll(); }, 5000);
            }
            void poll();
            return () => clearTimeout(timer);
          }, []);
          return (
            <div>
              {slots.map((s) => <button key={s.id} onClick={() => setSelected(s)}>{s.clinic}</button>)}
              {selected && <section><h3>{selected.clinic}</h3><p>{selected.status}</p></section>}
            </div>
          );
        }
      `,
      errors: [{ messageId: "noStaleSelectedSnapshot", data: { state: "selected", source: "slots", mechanism: "`setTimeout`" } }],
    },
    {
      name: "reports partial fallback bug where JSX still renders snapshot directly",
      filename: "src/partial-fallback.tsx",
      code: `
        import { useEffect, useState } from "react";
        interface Slot { id: string; clinic: string; status: string; }
        export function PartialFallbackView() {
          const [slots, setSlots] = useState<Slot[]>([]);
          const [selected, setSelected] = useState<Slot | null>(null);
          useEffect(() => {
            const load = async () => setSlots(await fetch("/api/slots").then((r) => r.json()));
            const id = setInterval(load, 5000);
            return () => clearInterval(id);
          }, []);
          const live = selected ? (slots.find((s) => s.id === selected.id) ?? selected) : null;
          return (
            <div>
              <span>{live?.status}</span>
              {slots.map((s) => <button key={s.id} onClick={() => setSelected(s)}>{s.clinic}</button>)}
              {selected && <aside><h3>{selected.clinic}</h3><p>{selected.status}</p></aside>}
            </div>
          );
        }
      `,
      errors: [{ messageId: "noStaleSelectedSnapshot", data: { state: "selected", source: "slots", mechanism: "`setInterval`" } }],
    },
    {
      name: "reports shallow spread copy, functional toggle, precomputed vars, render helper, ref WebSocket, Map+Object.assign, and auto-select-first-row",
      filename: "src/spread-toggle-and-ref-ws.tsx",
      code: `
        import { useEffect, useMemo, useRef, useState } from "react";
        interface Row { id: string; title: string; status: string; }
        export function SpreadAndToggleView() {
          const [rows, setRows] = useState<Row[]>([]);
          const [selSpread, setSelSpread] = useState<Row | null>(null);
          const [selToggle, setSelToggle] = useState<Row | null>(null);
          const [selPrecomp, setSelPrecomp] = useState<Row | null>(null);
          const [selHelper, setSelHelper] = useState<Row | null>(null);
          const [selAuto, setSelAuto] = useState<Row | null>(null);
          const [selMap, setSelMap] = useState<Row | null>(null);
          const wsRef = useRef<WebSocket | null>(null);
          useEffect(() => {
            wsRef.current = new WebSocket("wss://example.com/rows");
            wsRef.current.onmessage = (e: MessageEvent<string>) => {
              const next: Row[] = JSON.parse(e.data);
              setRows(next);
              setSelAuto((prev) => prev ?? next[0] ?? null);
            };
          }, []);
          const byId = useMemo(() => new Map(rows.map((r) => [r.id, r])), [rows]);
          const preTitle = selPrecomp?.title ?? "";
          const preStatus = selPrecomp?.status ?? "";
          function renderHelper(item: Row) {
            return <aside><h3>{item.title}</h3><p>{item.status}</p></aside>;
          }
          return (
            <div>
              {rows.map((r) => (
                <div key={r.id}>
                  <button onClick={() => setSelSpread({ ...r })}>A</button>
                  <button onClick={() => setSelToggle((prev) => (prev?.id === r.id ? null : r))}>B</button>
                  <button onClick={() => setSelPrecomp(r)}>C</button>
                  <button onClick={() => setSelHelper(r)}>D</button>
                  <button onClick={() => setSelAuto(r)}>E</button>
                  <button onClick={() => { const f = byId.get(r.id); if (f) setSelMap(Object.assign({}, f)); }}>F</button>
                </div>
              ))}
              {selSpread && <section><p>{selSpread.title}</p><p>{selSpread.status}</p></section>}
              {selToggle && <section><p>{selToggle.title}</p><p>{selToggle.status}</p></section>}
              {selPrecomp && <section><p>{preTitle}</p><p>{preStatus}</p></section>}
              {selHelper && renderHelper(selHelper)}
              {selAuto && <section><p>{selAuto.title}</p><p>{selAuto.status}</p></section>}
              {selMap && <section><p>{selMap.title}</p><p>{selMap.status}</p></section>}
            </div>
          );
        }
      `,
      errors: [
        { messageId: "noStaleSelectedSnapshot", data: { state: "selSpread", source: "rows", mechanism: "`WebSocket`" } },
        { messageId: "noStaleSelectedSnapshot", data: { state: "selToggle", source: "rows", mechanism: "`WebSocket`" } },
        { messageId: "noStaleSelectedSnapshot", data: { state: "selPrecomp", source: "rows", mechanism: "`WebSocket`" } },
        { messageId: "noStaleSelectedSnapshot", data: { state: "selHelper", source: "rows", mechanism: "`WebSocket`" } },
        { messageId: "noStaleSelectedSnapshot", data: { state: "selAuto", source: "rows", mechanism: "`WebSocket`" } },
        { messageId: "noStaleSelectedSnapshot", data: { state: "selMap", source: "rows", mechanism: "`WebSocket`" } },
      ],
    },
    {
      name: "reports truthiness test in defaultTab prop, table with columns+sortBy+onRowClick, useMemo derived detail, and block-body auto-select-first-row",
      filename: "src/table-memo-and-block-auto-select.tsx",
      code: `
        import { useEffect, useMemo, useState } from "react";
        interface Order { id: string; customer: string; status: string; }
        const COLUMNS = ["customer", "status"] as const;
        declare function Drawer(props: { defaultTab: string; children: React.ReactNode }): JSX.Element;
        declare function OrdersTable(props: { rows: Order[]; columns: readonly string[]; sortBy: string; onRowClick: (o: Order) => void }): JSX.Element;
        declare function OrderDetail(props: { order: Order }): JSX.Element;
        export function TableMemoAndBlockAutoSelectView() {
          const [orders, setOrders] = useState<Order[]>([]);
          const [sortBy] = useState("customer");
          const [selTab, setSelTab] = useState<Order | null>(null);
          const [selTable, setSelTable] = useState<Order | null>(null);
          const [selMemo, setSelMemo] = useState<Order | null>(null);
          const [selBlock, setSelBlock] = useState<Order | null>(null);
          useEffect(() => {
            async function load() {
              const fresh: Order[] = await fetch("/api/orders").then((r) => r.json());
              setOrders(fresh);
              setSelBlock((prev) => {
                if (prev === null) return fresh[0] ?? null;
                return prev;
              });
            }
            const id = setInterval(load, 5000);
            return () => clearInterval(id);
          }, []);
          const memoDetail = useMemo(() => (selMemo ? { customer: selMemo.customer, status: selMemo.status } : null), [selMemo]);
          return (
            <div>
              {orders.map((o) => (
                <div key={o.id}>
                  <button onClick={() => setSelTab(o)}>A</button>
                  <button onClick={() => setSelMemo(o)}>B</button>
                  <button onClick={() => setSelBlock(o)}>C</button>
                </div>
              ))}
              <OrdersTable rows={orders} columns={COLUMNS} sortBy={sortBy} onRowClick={setSelTable} />
              <Drawer defaultTab={selTab ? "overview" : "empty"}>
                {selTab && <div><h3>{selTab.customer}</h3><p>{selTab.status}</p></div>}
              </Drawer>
              {selTable && <OrderDetail order={selTable} />}
              {memoDetail && <div><h3>{memoDetail.customer}</h3><p>{memoDetail.status}</p></div>}
              {selBlock && <div><h3>{selBlock.customer}</h3><p>{selBlock.status}</p></div>}
            </div>
          );
        }
      `,
      errors: [
        { messageId: "noStaleSelectedSnapshot", data: { state: "selTab", source: "orders", mechanism: "`setInterval`" } },
        { messageId: "noStaleSelectedSnapshot", data: { state: "selTable", source: "orders", mechanism: "`setInterval`" } },
        { messageId: "noStaleSelectedSnapshot", data: { state: "selMemo", source: "orders", mechanism: "`setInterval`" } },
        { messageId: "noStaleSelectedSnapshot", data: { state: "selBlock", source: "orders", mechanism: "`setInterval`" } },
      ],
    },
    {
      name: "reports compound init-only && guard and TS non-null/as assertion reads",
      filename: "src/compound-guard-and-ts-assertions.tsx",
      code: `
        import { useEffect, useState } from "react";
        interface Order { id: string; customer: string; status: string; }
        export function CompoundGuardAndAssertionsView() {
          const [orders, setOrders] = useState<Order[]>([]);
          const [selected, setSelected] = useState<Order | null>(null);
          useEffect(() => {
            async function load() {
              const next: Order[] = await fetch("/api/orders").then((r) => r.json());
              setOrders(next);
              if (!selected && next[0]) setSelected(next[0]);
            }
            const id = setInterval(load, 5000);
            return () => clearInterval(id);
          }, []);
          return (
            <div>
              {orders.map((o) => <button key={o.id} onClick={() => setSelected(o)}>{o.customer}</button>)}
              {selected && <aside><h3>{selected!.customer}</h3><p>{(selected as Order).status}</p></aside>}
            </div>
          );
        }
      `,
      errors: [{ messageId: "noStaleSelectedSnapshot", data: { state: "selected", source: "orders", mechanism: "`setInterval`" } }],
    },
    {
      name: "reports detail sheet with onOpenChange, string status poll-until-done setTimeout, and unrelated render-time reset",
      filename: "src/sheet-poll-and-unrelated-reset.tsx",
      code: `
        import { useEffect, useState } from "react";
        interface Order { id: string; customer: string; status: string; }
        const FALLBACK: Order = { id: "0", customer: "None", status: "idle" };
        declare function OrderDetailSheet(props: { order: Order | null; open: boolean; onOpenChange: (open: boolean) => void }): JSX.Element;
        export function SheetAndUnrelatedResetView({ resetKey }: { readonly resetKey: number }) {
          const [orders, setOrders] = useState<Order[]>([]);
          const [prevKey, setPrevKey] = useState(resetKey);
          const [selSheet, setSelSheet] = useState<Order | null>(null);
          const [selReset, setSelReset] = useState<Order | null>(null);
          useEffect(() => {
            const id = setInterval(() => { void fetch("/api/orders").then((r) => r.json()).then(setOrders); }, 5000);
            return () => clearInterval(id);
          }, []);
          if (resetKey !== prevKey) {
            setPrevKey(resetKey);
            setSelReset(FALLBACK);
          }
          return (
            <div>
              {orders.map((o) => (
                <div key={o.id}>
                  <button onClick={() => setSelSheet(o)}>Sheet</button>
                  <button onClick={() => setSelReset(o)}>Reset</button>
                </div>
              ))}
              <OrderDetailSheet order={selSheet} open={selSheet !== null} onOpenChange={(open) => { if (!open) setSelSheet(null); }} />
              {selReset && <aside><h3>{selReset.customer}</h3><p>{selReset.status}</p></aside>}
            </div>
          );
        }
        export function PollUntilDoneView() {
          const [jobs, setJobs] = useState<Order[]>([]);
          const [selected, setSelected] = useState<Order | null>(null);
          useEffect(() => {
            let timer: ReturnType<typeof setTimeout>;
            async function poll() {
              const data = await fetch("/api/jobs").then((r) => r.json());
              setJobs(data.jobs);
              if (data.status !== "done") timer = setTimeout(() => { void poll(); }, 3000);
            }
            void poll();
            return () => clearTimeout(timer);
          }, []);
          return (
            <div>
              {jobs.map((j) => <button key={j.id} onClick={() => setSelected(j)}>{j.customer}</button>)}
              {selected && <aside><h3>{selected.customer}</h3><p>{selected.status}</p></aside>}
            </div>
          );
        }
      `,
      errors: [
        { messageId: "noStaleSelectedSnapshot", data: { state: "selSheet", source: "orders", mechanism: "`setInterval`" } },
        { messageId: "noStaleSelectedSnapshot", data: { state: "selReset", source: "orders", mechanism: "`setInterval`" } },
        { messageId: "noStaleSelectedSnapshot", data: { state: "selected", source: "jobs", mechanism: "`setTimeout`" } },
      ],
    },
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-stale-selected-snapshot"])).resolves.toBeGreaterThan(0);
});
