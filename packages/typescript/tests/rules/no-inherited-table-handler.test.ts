import { mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

import rule from "../../src/rules/no-inherited-table-handler.js";
import { ruleTester, typed, withDefaults } from "./_tester.js";

const TYPES = "type Handler = (input: string) => string; declare const start: Handler; declare function unknown(): string;";
const TABLE = `${TYPES} const HANDLERS: Readonly<Record<string, Handler | undefined>> = { start };`;
const RUN = 'export const run = (action: string) => HANDLERS[action]?.("");';

const root = mkdtempSync(join(tmpdir(), "no-inherited-table-handler-"));
writeFileSync(join(root, "tsconfig.json"), JSON.stringify({ compilerOptions: { strict: true, target: "ESNext", module: "ESNext", moduleResolution: "bundler", jsx: "preserve", types: [] } }));
writeFileSync(join(root, "tables.ts"), `${TYPES} export const HANDLERS: Record<string, Handler | undefined> = { start };`);

const inRun = (name: string, body: string) => ({ name, code: `${TABLE} export function run(action: string, input: string) { ${body} }` });
const caught = (read = "HANDLERS[action]", table = "HANDLERS", key = "action") => [{ messageId: "inherited", data: { read, table, key } }];
const caughtInRun = (name: string, body: string) => ({ ...inRun(name, body), errors: caught() });
const caughtKey = (name: string, parameter: string, key: string) =>
  ({ name, code: `${TABLE} export const run = (${parameter}) => HANDLERS[${key}]?.("");`, errors: caught(`HANDLERS[${key}]`, "HANDLERS", key) });

ruleTester({ lang: "tsx", cwd: root }).run("no-inherited-table-handler", rule, withDefaults({ filename: join(root, "run.tsx") }, typed({
  valid: [
    { name: "no type information", code: `${TABLE} ${RUN}`, settings: { sarj: { typeAware: false } } },
    { name: "a test", code: `${TABLE} ${RUN}`, filename: join(root, "run.test.ts") },
    { name: "a story", code: `${TABLE} ${RUN}`, filename: join(root, "run.stories.tsx") },
    { name: "a script", code: `${TABLE} ${RUN}`, filename: join(root, "scripts/run.ts") },
    { name: "generated code", code: `${TABLE} ${RUN}`, filename: join(root, "generated/run.ts") },
    { name: "a Map", code: `${TYPES} const HANDLERS = new Map(Object.entries({ start })); export const run = (action: string) => HANDLERS.get(action)?.("");` },
    { name: "texts", code: 'const LABELS: Record<string, string> = { start: "Start" }; export const label = (key: string) => LABELS[key] ?? key;' },
    { name: "objects with a function", code: `${TYPES} const TOOLS: Record<string, { run: Handler } | undefined> = { start: { run: start } }; export const run = (action: string) => TOOLS[action]?.run("");` },

    { name: "a union key", code: `${TYPES} const HANDLERS = { start, stop: start }; export const run = (action: "start" | "stop") => HANDLERS[action]("");` },
    { name: "a key that the schema closed", code: `${TABLE} export const run = (action: \`on:\${string}\`) => HANDLERS[action]?.("");` },
    { name: "any", code: `${TABLE} export const run = (action: any) => HANDLERS[action]?.("");` },
    inRun("a property name", 'return HANDLERS.start?.(input) ?? HANDLERS["stop"]?.(input);'),
    { name: "a key at module level", code: `${TABLE} declare const action: string; HANDLERS[action]?.("");` },

    { name: "a field of a record", code: `${TABLE} export const run = (item: { id: string }) => HANDLERS[item.id]?.("");` },
    { name: "a field of a record in a constant", code: `${TABLE} export function run(item: { id: string }) { const key = item.id; return HANDLERS[key]?.(""); }` },
    { name: "a pathname of a request", code: `${TABLE} export const run = (request: Request) => HANDLERS[new URL(request.url).pathname]?.("");` },
    { name: "a destructured pathname", code: `${TABLE} export function run(request: Request) { const { pathname } = new URL(request.url); return HANDLERS[pathname]?.(""); }` },
    { name: "the variable of a for...of", code: `${TABLE} export function all() { for (const name of Object.keys(HANDLERS)) HANDLERS[name]?.(""); }` },
    { name: "the variable of a for...in", code: `${TABLE} export function all() { for (const name in HANDLERS) HANDLERS[name]?.(""); }` },
    { name: "the entries of a loop", code: `${TABLE} export function all(steps: [string, string][]) { for (const [name, text] of steps) HANDLERS[name]?.(text); }` },
    { name: "the parameter of a callback", code: `${TABLE} export const all = (names: string[]) => names.filter(Boolean).map((name) => HANDLERS[name]?.(""));` },
    { name: "a destructured parameter of a callback", code: `${TABLE} export const all = (columns?: { id: string }[]) => columns?.map(({ id }) => HANDLERS[id]?.(""));` },
    inRun("a template in a constant", "const key = `${input}:${action}`; return HANDLERS[key]?.(input);"),
    inRun("a cache", 'const cache: Record<string, Handler> = {}; if (!(action in cache)) cache[action] = start; return cache[action]?.(input);'),

    inRun("only compared", "const handler = HANDLERS[action]; return handler === undefined || !handler || HANDLERS[action] === start;"),
    inRun("only tested by if", 'if (HANDLERS[action]) return "known"; return input;'),
    inRun("only tested by a conditional", 'return HANDLERS[action] ? "known" : input;'),
    inRun("only tested by &&", 'return HANDLERS[action] && "known";'),
    inRun("looked up in a list", "return Boolean(HANDLERS[action]) || [start].includes(HANDLERS[action]!) || [start].indexOf(HANDLERS[action]!) > 0 || new Set([start]).has(HANDLERS[action]!);"),
    inRun("the name of the function", "return HANDLERS[action]?.name;"),
    inRun("the key of another read", "const names = new Map<unknown, string>(); return ({} as Record<string, string>)[HANDLERS[action]!.name] ?? names.size;"),
    inRun("a destructured field", "const { length } = HANDLERS[action]!; const { [HANDLERS[action]!.name]: text } = { input } as Record<string, string>; console.log(text); return length;"),
    inRun("the default of a parameter", "const inner = (handler = HANDLERS[action]) => input; return inner();"),

    inRun("own key, returned", "return Object.hasOwn(HANDLERS, action) ? HANDLERS[action] : undefined;"),
    inRun("own key, called", "return (Object.hasOwn(HANDLERS, action) ? HANDLERS[action] : undefined)?.(input);"),
    inRun("own key, stored", "const handler = Object.hasOwn(HANDLERS, action) ? HANDLERS[action] : undefined; return handler?.(input);"),
    inRun("own key, with a default", "const handler = (Object.hasOwn(HANDLERS, action) ? HANDLERS[action] : undefined) ?? start; return handler(input);"),
    inRun("own key, with a default inside", "return Object.hasOwn(HANDLERS, action) ? (HANDLERS[action] ?? start) : start;"),
    inRun("own key before &&", "return Object.hasOwn(HANDLERS, action) && HANDLERS[action]?.(input);"),
    inRun("own key with an exit", "if (!Object.hasOwn(HANDLERS, action)) return unknown(); return HANDLERS[action]?.(input);"),
    inRun("own key with an exit in else", 'let text = input; if (Object.hasOwn(HANDLERS, action)) { text += "."; } else { return unknown(); } return HANDLERS[action]?.(text);'),
    inRun("own key around the read", "let text = input; if (Object.hasOwn(HANDLERS, action)) { text = HANDLERS[action]?.(input) ?? input; } return text;"),
    inRun("own key around the use", "const handler = HANDLERS[action]; if (Object.hasOwn(HANDLERS, action)) { return handler?.(input); } return unknown();"),
    inRun("own key in a conditional around the use", "const handler = HANDLERS[action]; return Object.hasOwn(HANDLERS, action) ? handler?.(input) : unknown();"),
    inRun("own key in a variable", "const isKnown = Object.hasOwn(HANDLERS, action); if (!isKnown) return unknown(); return HANDLERS[action]?.(input);"),
    inRun("own key with an assertion", "if (!Object.hasOwn(HANDLERS, action!)) return unknown(); return HANDLERS[action]?.(input);"),
    inRun("own key around a callback", "if (!Object.hasOwn(HANDLERS, action)) return unknown(); return [input].map((item) => HANDLERS[action]?.(item));"),
    inRun("the list of keys", "if (!Object.keys(HANDLERS).includes(action)) return unknown(); return HANDLERS[action]?.(input);"),
    { name: "a second lookup that rejects", code: `${TABLE} const OWNERS = new Map([["start", "care"]]); export function run(action: string) { const handler = HANDLERS[action]; const owner = OWNERS.get(action); if (handler === undefined || owner === undefined) return unknown(); return handler(owner); }` },
    { name: "a check in a function", code: `${TABLE} declare function isKnown(key: string): boolean; export const run = (action: string) => isKnown(action) ? HANDLERS[action]?.("") : "";` },
    { name: "a check in a function that gets the table first", code: `${TABLE} declare function has(table: object, key: string): boolean; export const run = (action: string) => has(HANDLERS, action) ? HANDLERS[action]?.("") : "";` },
  ],
  invalid: [
    caughtInRun("called after a check for undefined", "const handler = HANDLERS[action]; if (handler === undefined) return unknown(); return handler(input);"),
    caughtInRun("called at once", "return HANDLERS[action]?.(input);"),
    caughtInRun("called with an assertion", "return HANDLERS[action]!(input);"),
    caughtInRun("called with call", 'return HANDLERS[action]?.call(null, input) ?? "";'),
    caughtInRun("returned", "return HANDLERS[action] ?? null;"),
    { name: "returned by an arrow", code: `${TABLE} export const find = (action: string) => HANDLERS[action];`, errors: caught() },
    { name: "returned from an optional table", code: `${TYPES} declare const HANDLERS: Record<string, Handler> | undefined; export function run(action: string) { return HANDLERS?.[action]; }`, errors: caught("HANDLERS?.[action]") },
    caughtInRun("passed on", "const handler = HANDLERS[action]; return handler && [input].map(handler);"),
    caughtInRun("passed in an object", "const box = { handler: HANDLERS[action] }; return box;"),
    caughtInRun("passed to a component", "const button = <button onClick={HANDLERS[action] as never} />; return button;"),
    caughtInRun("in a conditional", "const handler = input ? HANDLERS[action] : start; return handler?.(input);"),
    { name: "awaited", code: `${TABLE} export async function run(action: string) { const handler = await HANDLERS[action]; return handler?.(""); }`, errors: caught() },
    caughtInRun("a variable that reads itself", "var handler: Handler | undefined = handler || HANDLERS[action]; return handler?.(input);"),

    { name: "an imported table", code: `import { HANDLERS } from "./tables"; ${RUN}`, errors: caught() },
    { name: "a table from entries", code: `${TYPES} const HANDLERS: Record<string, Handler> = Object.fromEntries([["start", start]]); ${RUN}`, errors: caught() },
    { name: "a table that is a parameter", code: `${TYPES} export const run = (HANDLERS: Record<string, Handler>, action: string) => HANDLERS[action]?.("");`, errors: caught() },
    { name: "a table in a class", code: `${TYPES} export class Router { readonly #own: Record<string, Handler> = { start }; run(action: string) { return this.#own[action]?.(""); } }`, errors: caught("this.#own[action]", "this.#own") },
    { name: "a table of tables", code: `${TABLE} const OF = { care: HANDLERS, survey: HANDLERS }; export const run = (agent: "care" | "survey", action: string) => OF[agent][action]?.("");`, errors: caught("OF[agent][action]", "OF[agent]") },

    caughtKey("a field of a request", "request: { action: string }", "request.action"),
    caughtKey("a field of a nested body", "ctx: { body: { action: string } }", "ctx.body.action"),
    caughtKey("a field of an input in camel case", "toolInput: { name: string }", "toolInput.name"),
    caughtKey("an entry of a record", "words: string[]", "words[0]!"),
    caughtKey("a default for an open key", "action?: string", 'action ?? "start"'),
    { name: "a field of a request in a constant", code: `${TABLE} export function run(body: { action: string }) { const action = body.action; return HANDLERS[action]?.(""); }`, errors: caught() },
    { name: "a part of a pathname", code: `${TABLE} export function run(url: URL) { const pathname = url.pathname.slice(1); return HANDLERS[pathname]?.(""); }`, errors: caught("HANDLERS[pathname]", "HANDLERS", "pathname") },

    { name: "the entries of a request", code: `${TABLE} export function run(body: Record<string, string>) { for (const [action, text] of Object.entries(body)) HANDLERS[action]?.(text); }`, errors: caught() },
    { name: "the parameter of a callback for a request", code: `${TABLE} export const run = (input: string[]) => input.map((action) => HANDLERS[action]?.(""));`, errors: caught() },
    { name: "the parameter of an event listener", code: `${TABLE} export const run = (socket: { on(name: string, listener: (action: string) => void): void }) => socket.on("tool", (action) => { HANDLERS[action]?.(""); });`, errors: caught() },
    { ...inRun("a template without fixed text in a constant", "const key = `${action}`; return HANDLERS[key]?.(input);"), errors: caught("HANDLERS[key]", "HANDLERS", "key") },
    caughtInRun("a write to another table", "const own: Record<string, Handler> = { start }; own[action] = start; const handler = HANDLERS[action]; return handler?.(input);"),
    { ...inRun("taken out of a registry", "const own: Record<string, Handler> = { start }; const handler = own[action]; own[action] = start; return handler?.(input);"), errors: caught("own[action]", "own") },
    caughtInRun("a comparison before the call", "if (HANDLERS[action] === undefined) return unknown(); return HANDLERS[action](input);"),
    caughtInRun("an assignment of the value", "let handler: Handler | undefined; handler = HANDLERS[action]; console.log(handler === start); return HANDLERS[action]?.(input);"),
    { name: "a write in another function", code: `${TYPES} const own: Record<string, Handler> = {}; export function add(action: string) { own[action] = start; } export const run = (action: string) => own[action]?.("");`, errors: caught("own[action]", "own") },

    caughtInRun("a check that logs", 'if (["start"].includes(action)) console.log(action); return HANDLERS[action]?.(input);'),
    caughtInRun("a call in the same block", "if (input) { console.log(action); return HANDLERS[action]?.(input); } return input;"),
    caughtInRun("a check that reads itself", "var isKnown: boolean = isKnown || Object.hasOwn(HANDLERS, action); return HANDLERS[action]?.(input);"),
    caughtInRun("in, which also finds inherited names", "if (!(action in HANDLERS)) return unknown(); return HANDLERS[action]?.(input);"),
    caughtInRun("a check of another key", "if (!Object.hasOwn(HANDLERS, input)) return unknown(); return HANDLERS[action]?.(input);"),
    caughtInRun("a label before the call", "const LABELS = new Map([[input, input]]); const label = LABELS.get(action) ?? action; return HANDLERS[action]?.(label);"),
    caughtInRun("a check after the use", "const result = HANDLERS[action]?.(input); if (!Object.hasOwn(HANDLERS, action)) return unknown(); return result;"),
    { name: "a check in another function", code: `${TABLE} export function isKnown(action: string) { if (!Object.hasOwn(HANDLERS, action)) return false; return true; } ${RUN}`, errors: caught() },
    caughtInRun("a check in a callback", "const check = () => { if (!Object.hasOwn(HANDLERS, action)) return unknown(); return input; }; return HANDLERS[action]?.(check());"),
    { name: "a call that is about something else", code: `${TABLE} declare function tokenFor(input: string, key: string): string | null; export function run(action: string) { const token = tokenFor("", action); if (token === null) return unknown(); return HANDLERS[action]?.(token); }`, errors: caught() },
  ],
})));
