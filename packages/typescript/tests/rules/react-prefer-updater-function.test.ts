import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/react-prefer-updater-function.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

const IMPORT = "import { useEffect, useReducer, useRef, useState } from 'react'; ";
const LIST = "const [items, setItems] = useState<string[]>([]);";
const COUNT = "const [count, setCount] = useState(0);";

function view(state: string, body: string, imports = IMPORT): string {
  return `${imports}export function View({ item, load }: { item: string; load: () => Promise<string> }) { ${state} ${body} return null; }`;
}

const STALE = { messageId: "preferUpdaterFunction" } as const;

ruleTester({ lang: "tsx" }).run("react-prefer-updater-function", rule, {
  valid: [
    { name: "array updater", filename: "view.tsx", code: view(LIST, "const add = () => setItems((previous) => [...previous, item]);") },
    { name: "function-expression updater", filename: "view.tsx", code: view(LIST, "const add = () => setItems(function (previous) { return [...previous, item]; });") },
    { name: "updater behind an erased cast", filename: "view.tsx", code: view(LIST, "const add = () => setItems(((previous: string[]) => [...previous, item]) as (previous: string[]) => string[]);") },
    { name: "updater parameter shadows the state", filename: "view.tsx", code: view(LIST, "const add = () => setItems((items) => [...items, item]);") },
    { name: "new value does not read the state", filename: "view.tsx", code: view(LIST, "const reset = () => setItems([item]);") },
    { name: "spread of another value", filename: "view.tsx", code: view("const [filters, setFilters] = useState({ page: 1 }); const defaults = { page: 1 };", "const reset = () => setFilters({ ...defaults });") },
    { name: "identity write", filename: "view.tsx", code: view(LIST, "const keep = () => setItems(items);") },
    { name: "identity write behind an erased cast", filename: "view.tsx", code: view(LIST, "const keep = () => setItems(items as string[]);") },
    { name: "shadowed state in a callback parameter", filename: "view.tsx", code: view(LIST, "const merge = (items: string[]) => setItems([...items, item]);") },
    { name: "shadowed state in a block", filename: "view.tsx", code: view(LIST, "const seed = () => { const items = ['first']; setItems([...items, item]); };") },
    { name: "shadowed setter parameter", filename: "view.tsx", code: view(LIST, "const apply = (setItems: (next: string[]) => void) => setItems([...items, item]);") },
    { name: "another state's setter", filename: "view.tsx", code: view(`${COUNT} const [total, setTotal] = useState(0);`, "const sync = () => setTotal(count + 1);") },
    { name: "property spelled like the state", filename: "view.tsx", code: view(COUNT, "const sync = (stats: { count: number }) => setCount(stats.count + 1);") },
    { name: "object key spelled like the state", filename: "view.tsx", code: view(LIST, "const reset = () => setItems(Object.values({ items: item }));") },
    { name: "state read only inside a nested function", filename: "view.tsx", code: view("const [handlers, setHandlers] = useState({ done: () => {} });", "const rebind = () => setHandlers({ done: () => console.info(handlers) });") },
    { name: "type-only state read", filename: "view.tsx", code: view(LIST, "const reset = () => setItems([] as typeof items);") },
    { name: "ref read with a state-like member", filename: "view.tsx", code: view(`${COUNT} const latest = useRef(0);`, "const sync = () => setCount(latest.current + 1);") },
    { name: "local alias is outside the direct-argument model", filename: "view.tsx", code: view(LIST, "const add = () => { const next = [...items, item]; setItems(next); };") },
    { name: "awaited server result for the state", filename: "view.tsx", code: view(LIST, "const save = async (send: (rows: string[]) => Promise<string[]>) => setItems(await send(items));") },
    { name: "aliased setter is outside the binding model", filename: "view.tsx", code: view(LIST, "const update = setItems; const add = () => update([...items, item]);") },
    { name: "object-destructured state is outside the binding model", filename: "view.tsx", code: view("const [{ total }, setStats] = useState({ total: 0 });", "const add = () => setStats({ total: total + 1 });") },
    { name: "spread arguments", filename: "view.tsx", code: view(LIST, "const add = (...next: [string[]]) => setItems(...next);") },
    { name: "extra arguments", filename: "view.tsx", code: view(LIST, "const add = () => (setItems as (next: string[], tag: string) => void)([...items, item], 'tag');") },
    { name: "reassigned setter", filename: "view.tsx", code: view("let [count, setCount] = useState(0);", "setCount = (next: number) => console.info(next); const add = () => setCount(count + 1);") },
    { name: "reassigned state", filename: "view.tsx", code: view("let [count, setCount] = useState(0);", "count = 2; const add = () => setCount(count + 1);") },
    { name: "useReducer dispatch", filename: "view.tsx", code: view("const [state, dispatch] = useReducer((current: string[], next: string[]) => next, []);", "const add = () => dispatch([...state, item]);") },
    {
      name: "custom hook returning the state tuple",
      filename: "view.tsx",
      code: `${IMPORT}function useList() { return useState<string[]>([]); } export function View({ item }: { item: string }) { const [items, setItems] = useList(); const add = () => setItems([...items, item]); return null; }`,
    },
    {
      name: "setter received as a prop",
      filename: "view.tsx",
      code: `${IMPORT}function Editor({ items, setItems }: { items: string[]; setItems: (next: string[]) => void }) { return <button type="button" onClick={() => setItems([...items, 'next'])} />; } export function View() { ${LIST} return <Editor items={items} setItems={setItems} />; }`,
    },
    {
      name: "setter read through props",
      filename: "view.tsx",
      code: `${IMPORT}export function Editor(props: { items: string[]; setItems: (next: string[]) => void }) { return <button type="button" onClick={() => props.setItems([...props.items, 'next'])} />; }`,
    },
    { name: "useState from another module", filename: "view.tsx", code: view(LIST, "const add = () => setItems([...items, item]);", "import { useState } from './store'; ") },
    { name: "type-only React import", filename: "view.tsx", code: view(LIST, "const add = () => setItems([...items, item]);", "import type { useState } from 'react'; ") },
    { name: "local useState shadows React", filename: "view.tsx", code: `${IMPORT}export function View({ item, useState }: { item: string; useState: <T>(value: T) => [T, (next: T) => void] }) { ${LIST} const add = () => setItems([...items, item]); return null; }` },
    { name: "render-phase update from the previous render", filename: "view.tsx", code: view("const [dialog, setDialog] = useState({ open: false, request: item });", "if (dialog.request !== item) { setDialog({ open: dialog.open, request: item }); }") },
    {
      name: "render-phase update in a custom hook",
      filename: "view.ts",
      code: `${IMPORT}export function useOpeningCount(open: boolean) { const [opening, setOpening] = useState({ count: 0, open }); if (opening.open !== open) setOpening({ count: opening.count + 1, open }); return opening.count; }`,
    },
    { name: "generated module", filename: "view.tsx", code: `// @generated\n${view(LIST, "const add = () => setItems([...items, item]);")}` },
  ],
  invalid: [
    { name: "array spread in a handler", filename: "view.tsx", code: view(LIST, "const add = () => setItems([...items, item]);"), errors: [{ ...STALE, data: { setter: "setItems", state: "items" } }] },
    { name: "arithmetic on the state", filename: "view.tsx", code: view(COUNT, "const increment = () => setCount(count + 1);"), errors: [STALE] },
    { name: "object spread", filename: "view.tsx", code: view("const [form, setForm] = useState({ name: '', email: '' });", "const rename = (name: string) => setForm({ ...form, name });"), errors: [STALE] },
    { name: "after an await", filename: "view.tsx", code: view(LIST, "const add = async () => { const next = await load(); setItems([...items, next]); };"), errors: [STALE] },
    { name: "promise continuation", filename: "view.tsx", code: view(LIST, "const add = () => load().then((next) => setItems([...items, next]));"), errors: [STALE] },
    { name: "timer inside an effect", filename: "view.tsx", code: view(COUNT, "useEffect(() => { const id = setInterval(() => setCount(count + 1), 1000); return () => clearInterval(id); }, [count]);"), errors: [STALE] },
    { name: "two writes in one handler", filename: "view.tsx", code: view(COUNT, "const twice = () => { setCount(count + 1); setCount(count + 1); };"), errors: [STALE, STALE] },
    { name: "member call on the state", filename: "view.tsx", code: view(LIST, "const remove = () => setItems(items.filter((value) => value !== item));"), errors: [STALE] },
    { name: "member read on the state", filename: "view.tsx", code: view("const [count, setCount] = useState({ value: 0 });", "const increment = () => setCount({ value: count.value + 1 });"), errors: [STALE] },
    { name: "optional member read on the state", filename: "view.tsx", code: view("const [user, setUser] = useState<{ name: string } | null>(null);", "const rename = () => setUser({ name: user?.name ?? item });"), errors: [STALE] },
    { name: "toggle", filename: "view.tsx", code: view("const [open, setOpen] = useState(false);", "const toggle = () => setOpen(!open);"), errors: [STALE] },
    { name: "conditional on the state", filename: "view.tsx", code: view("const [selected, setSelected] = useState<string | null>(null);", "const pick = () => setSelected(selected === item ? null : item);"), errors: [STALE] },
    { name: "template built from the state", filename: "view.tsx", code: view("const [label, setLabel] = useState('');", "const append = () => setLabel(`${label}${item}`);"), errors: [STALE] },
    { name: "state read beside a nested callback", filename: "view.tsx", code: view(LIST, "const trim = () => setItems(items.map((value) => (value === item ? value.trim() : value)));"), errors: [STALE] },
    { name: "names that ignore the setX convention", filename: "view.tsx", code: view("const [rows, update] = useState<string[]>([]);", "const add = () => update([...rows, item]);"), errors: [{ ...STALE, data: { setter: "update", state: "rows" } }] },
    { name: "renamed React import", filename: "view.tsx", code: view("const [items, setItems] = useLocalState<string[]>([]);", "const add = () => setItems([...items, item]);", "import { useState as useLocalState } from 'react'; "), errors: [STALE] },
    { name: "namespace React import", filename: "view.tsx", code: view("const [items, setItems] = React.useState<string[]>([]);", "const add = () => setItems([...items, item]);", "import * as React from 'react'; "), errors: [STALE] },
    { name: "default React import", filename: "view.tsx", code: view("const [items, setItems] = React.useState<string[]>([]);", "const add = () => setItems([...items, item]);", "import React from 'react'; "), errors: [STALE] },
    { name: "erased wrappers around the argument", filename: "view.tsx", code: view(LIST, "const add = () => setItems([...(items as readonly string[]), item] as string[]);"), errors: [STALE] },
    { name: "repeated render-phase updates in a callback", filename: "view.tsx", code: view(COUNT, "[item, item].forEach(() => setCount(count + 1));"), errors: [STALE] },
    { name: "state read beside a value derived from it", filename: "view.tsx", code: view("const [draft, setDraft] = useState({ settings: { temperature: 1 } }); const { settings } = draft;", "const tune = (temperature: number) => setDraft({ ...draft, settings: { ...settings, temperature } });"), errors: [STALE] },
    { name: "never-reassigned let binding", filename: "view.tsx", code: view("let [count, setCount] = useState(0);", "const increment = () => setCount(count + 1);"), errors: [STALE] },
    { name: "setter declared after its caller", filename: "view.tsx", code: view("function increment() { setCount(count + 1); }", `${COUNT} void increment;`), errors: [STALE] },
    {
      name: "inside a custom hook that owns the state",
      filename: "view.ts",
      code: `${IMPORT}export function useCounter() { ${COUNT} return { count, increment: () => setCount(count + 1) }; }`,
      output: `${IMPORT}export function useCounter() { ${COUNT} return { count, increment: () => setCount((previous) => previous + 1) }; }`,
      errors: [STALE],
    },
    {
      name: "parent handler passed to a child",
      filename: "view.tsx",
      code: `${IMPORT}function Editor({ onAdd }: { onAdd: () => void }) { return <button type="button" onClick={onAdd} />; } export function View() { ${LIST} return <Editor onAdd={() => setItems([...items, 'next'])} />; }`,
      errors: [STALE],
    },
  ],
});

function viewUsingState(state: string, body: string): string {
  return view(state, `${body} console.info(${/^const \[(\w+)/u.exec(state)?.[1] ?? ""});`);
}

const HANDLER_FIXES = [
  ["a toggle", "const [open, setOpen] = useState(false);", "const run = () => setOpen(!open);", "const run = () => setOpen((previous) => !previous);"],
  ["a toggle with a boolean type argument", "const [open, setOpen] = useState<boolean>(item.startsWith('a'));", "const run = () => setOpen(!open);", "const run = () => setOpen((previous) => !previous);"],
  ["a sum with a number parameter", COUNT, "const run = (step: number) => setCount(count + step);", "const run = (step: number) => setCount((previous) => previous + step);"],
  ["a toggle after other setters and event methods", "const [open, setOpen] = useState(false); const [sub, setSub] = useState(0);", "const run = (event: MouseEvent) => { event.preventDefault(); setSub(0); setOpen(!open); };", "const run = (event: MouseEvent) => { event.preventDefault(); setSub(0); setOpen((previous) => !previous); };"],
  ["a computed string key", "const [form, setForm] = useState({ name: '' });", "const run = (key: string, value: string) => setForm({ ...form, [key]: value });", "const run = (key: string, value: string) => setForm((previous) => ({ ...previous, [key]: value }));"],
  ["an awaited value", LIST, "const run = async () => { const next = await load(); setItems([...items, next]); };", "const run = async () => { const next = await load(); setItems((previous) => [...previous, next]); };"],
  ["an increment", COUNT, "const run = () => setCount(count + 1);", "const run = () => setCount((previous) => previous + 1);"],
  ["an array spread", LIST, "const run = () => setItems([...items, item]);", "const run = () => setItems((previous) => [...previous, item]);"],
  ["an object spread", "const [form, setForm] = useState({ name: '' });", "const run = (name: string) => setForm({ ...form, name });", "const run = (name: string) => setForm((previous) => ({ ...previous, name }));"],
  ["a shorthand state field", "const [count, setCount] = useState({ count: {} });", "const run = () => setCount({ count });", "const run = () => setCount((previous) => ({ count: previous }));"],
  ["every read of the state", COUNT, "const run = () => setCount(count > 9 ? 0 : count + 1);", "const run = () => setCount((previous) => previous > 9 ? 0 : previous + 1);"],
  ["a call after an await", COUNT, "const run = async () => { await load(); setCount(count + 1); };", "const run = async () => { await load(); setCount((previous) => previous + 1); };"],
  ["a commented argument", COUNT, "const run = () => setCount(/* next */ count + 1);", "const run = () => setCount(/* next */ (previous) => previous + 1);"],
] as const;

const MANUAL = [
  ["event fields, which React clears before an updater runs", "const [form, setForm] = useState({ name: '' });", "const run = (event: { currentTarget: { value: string } }) => setForm({ ...form, name: event.currentTarget.value });"],
  ["a ref read", `${COUNT} const step = useRef(1);`, "const run = () => setCount(count + step.current);"],
  ["a call", LIST, "const run = () => setItems([...items, crypto.randomUUID()]);"],
  ["a call on the state", LIST, "const run = () => setItems(items.filter((value) => value !== item));"],
  ["a local that may hold old state", "const [draft, setDraft] = useState({ rows: ['a'] }); const { rows } = draft;", "const run = () => setDraft({ ...draft, rows: [...rows, item] });"],
  ["a reassigned parameter", COUNT, "const run = (step: number) => { step += 1; setCount(count + step); };"],
  ["a state that a guard can narrow", "const [user, setUser] = useState<{ name: string } | null>(null);", "const run = () => { if (user !== null) setUser({ ...user, name: item }); };"],
  ["a state that starts undefined", "const [count, setCount] = useState<number>();", "const run = () => { if (count !== undefined) setCount(count + 1); };"],
  ["a member of the state", "const [box, setBox] = useState({ value: 0 });", "const run = () => setBox({ value: box.value + 1 });"],
  ["a spread of another object", LIST, "const run = (extra: string[]) => { setItems([...items, ...extra]); extra.pop(); };"],
  ["a file list that its input empties", "const [files, setFiles] = useState<File[]>([]);", "const run = (list: FileList | null) => setFiles([...files, ...(list ?? [])]);"],
  ["a conditional spread of another object", "const [form, setForm] = useState({ name: '' });", "const run = (on: boolean, patch: { name?: string }) => { setForm({ ...form, ...(on && patch) }); delete patch.name; };"],
  ["a spread awaited value", LIST, "const run = async (list: () => Promise<string[]>) => { const next = await list(); setItems([...items, ...(next ?? [])]); next.length = 0; };"],
  ["a template of a mutable parameter", "const [label, setLabel] = useState('');", "const run = (parts: string[]) => { setLabel(`${label}${parts}`); parts.length = 0; };"],
  ["a key check on a mutable parameter", "const [on, setOn] = useState(false);", "const run = (map: { a?: string }) => { setOn(on || 'a' in map); delete map.a; };"],
  ["a toggle whose state may be any", "const [open, setOpen] = useState(JSON.parse('false'));", "const run = () => setOpen(!open);"],
  ["a cast state tuple", "const [label, setLabel] = useState('') as [string, (next: string) => void];", "const run = () => setLabel(label + 'a');"],
  ["a cast of the whole value", "const [form, setForm] = useState({ name: '' });", "const run = (name: string) => setForm({ ...form, name } as typeof form);"],
  ["a helper that writes the state first", "const [open, setOpen] = useState(false); const closeAll = () => { setOpen(false); };", "const run = () => { closeAll(); setOpen(!open); };"],
  ["a state that another handler also writes", "const [open, setOpen] = useState(false); const close = () => { setOpen(false); };", "const run = () => setOpen(!open);"],
  ["a handler with two uses", "const [open, setOpen] = useState(false);", "const run = () => setOpen(!open); console.info([run, run]);"],
  ["a function declaration with two uses", "const [open, setOpen] = useState(false);", "function run() { setOpen(!open); } console.info([run, run]);"],
  ["a value that was also sent elsewhere", "const [open, setOpen] = useState(false);", "const run = async (save: (next: boolean) => Promise<void>) => { await save(!open); setOpen(!open); };"],
  ["a parameter that may be an updater", "const [open, setOpen] = useState(false);", "const run = (locked: boolean, next: React.SetStateAction<boolean>) => setOpen(locked ? open : next);"],
  ["an annotated state tuple", "const [open, setOpen]: [boolean, (next: boolean) => void] = useState(false);", "const run = () => setOpen(!open);"],
  ["a result requested with the state", LIST, "const run = async (send: (rows: string[]) => Promise<string>) => { const next = await send(items); setItems([...items, next]); };"],
  ["a loop", COUNT, "const run = () => { for (const step of [1, 2]) { console.info(step); setCount(count + 1); } };"],
  ["a callback that may run more than once", COUNT, "[item, item].forEach(() => setCount(count + 1));"],
  ["a name that is already taken", LIST, "const run = (previous: string) => setItems([...items, previous]);"],
] as const;

ruleTester({ lang: "tsx" }).run("react-prefer-updater-function autofix", rule, {
  valid: HANDLER_FIXES.map(([name, state, , after]) => ({ name: `keeps the fixed form of ${name}`, filename: "view.tsx", code: viewUsingState(state, after) })),
  invalid: [
    ...HANDLER_FIXES.map(([name, state, before, after]) => ({
      name: `fixes ${name}`, filename: "view.tsx", code: viewUsingState(state, before), output: viewUsingState(state, after), errors: [STALE],
    })),
    ...MANUAL.map(([name, state, before]) => ({
      name: `leaves ${name}`, filename: "view.tsx", code: viewUsingState(state, before), output: null, errors: [STALE],
    })),
    {
      name: "leaves the only read of the state, which would become unused",
      filename: "view.tsx",
      code: view(COUNT, "const run = () => setCount(count + 1);"),
      output: null,
      errors: [STALE],
    },
    {
      name: "leaves nested click targets, whose updaters would cancel out",
      filename: "view.tsx",
      code: `${IMPORT}export function Row() { const [open, setOpen] = useState(false); return <div onClick={() => setOpen(!open)}><button onClick={() => setOpen(!open)}>{String(open)}</button></div>; }`,
      output: null,
      errors: [STALE, STALE],
    },
    {
      name: "leaves two handlers that hold the only reads of the state",
      filename: "view.tsx",
      code: view(COUNT, "const first = () => setCount(count + 1); const second = () => setCount(count + 1);"),
      output: null,
      errors: [STALE, STALE],
    },
    {
      name: "leaves two writes, which would start to add up",
      filename: "view.tsx",
      code: viewUsingState(COUNT, "const run = () => { setCount(count + 1); setCount(count + 1); };"),
      output: null,
      errors: [STALE, STALE],
    },
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["react-prefer-updater-function"])).resolves.toBeGreaterThan(0);
});
