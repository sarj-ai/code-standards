import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

import { afterAll, expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-cross-request-promise.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

const ROOT = mkdtempSync(join(tmpdir(), "no-cross-request-promise-"));
for (const [path, text] of Object.entries({
  "package.json": "{}",
  "worker/package.json": "{}",
  "worker/wrangler.jsonc": "{}",
  "json/wrangler.json": "{}",
  "toml/wrangler.toml": "",
  "node/package.json": "{}",
  "worker/packages/node/package.json": "{}",
})) {
  mkdirSync(join(ROOT, path, ".."), { recursive: true });
  writeFileSync(join(ROOT, path), text);
}
afterAll(() => { rmSync(ROOT, { recursive: true, force: true }); });

const inWorker = (path: string): string => join(ROOT, "worker", path);
const silent = (name: string, code: string, filename = inWorker("src/db.ts")) => ({ name, code, filename });
const reported = (name: string, code: string, at: string, filename = inWorker("src/db.ts")) => {
  const before = code.slice(0, code.indexOf(at)).split("\n");
  return { name, code, filename, errors: [{ messageId: "sharedPromise", line: before.length, column: (before.at(-1)?.length ?? 0) + 1 }] };
};

const LET = "let ready: Promise<unknown> | null = null;\n";
const START = 'db.prepare("CREATE TABLE IF NOT EXISTS a (id)").run()';
const memo = (start: string, before = ""): string => `${before}${LET}export async function ensure(db: D1Database, env: Env) { ready ??= ${start}; await ready; }`;
const SCHEMA_MEMO = memo(START);
const MAP = "const running = new Map<string, Promise<string>>();\n";
const LOAD = "async function load(id: string) { const r = await fetch(`https://a.example/${id}`); return r.text(); }\n";

ruleTester({ cwd: ROOT }).run("no-cross-request-promise", rule, {
  valid: [
    silent("assigned while the module loads", `${LET}ready = ${START};\nexport async function ensure() { await ready; log("ready"); }`),
    silent("awaited where it is written", `${LET}export async function save(db: D1Database) { await (ready = ${START}); }`),
    silent("a set made with its first promise", `const writes = new Map<string, Set<Promise<unknown>>>();\nexport async function save(db: D1Database, id: string) { writes.set(id, new Set([${START}])); await other(); await Promise.all(writes.get(id) ?? []); }`),
    silent("an object made with a statement", `let client: Client | null = null;\nexport function open(db: D1Database) { client ??= new Client(db.prepare("SELECT id FROM a")); return client; }`),
    silent("an async initializer that only prepares a statement", memo('makeStatement(db)', 'async function makeStatement(db: D1Database) { return db.prepare("SELECT id FROM a"); }\n')),
    silent("a string from env", memo('sign(env.ORIGIN.split(","))', 'import { sign } from "./sign";\n')),
    silent("a string from a function named for env", memo('sign(getEnv("SECRET"))', 'import { sign } from "./sign";\n')),
    silent("a flag set after success", `let ready = false;\nexport async function ensure(db: D1Database) { if (ready) return; await ${START}; ready = true; }`),
    silent("a finished value", `const texts = new Map<string, string>();\n${LOAD}export async function read(id: string) { const known = texts.get(id); if (known) return known; const text = await load(id); texts.set(id, text); return text; }`),
    silent("an awaited start", `let ready: Promise<unknown> | null = null;\nexport async function ensure(db: D1Database) { ready ??= await ${START}; return ready; }`),

    silent("a package without a wrangler file", SCHEMA_MEMO, join(ROOT, "node/src/db.ts")),
    silent("a package without a wrangler file in a Worker's folder", SCHEMA_MEMO, join(ROOT, "worker/packages/node/src/db.ts")),
    silent("the working directory without a wrangler file", SCHEMA_MEMO, join(ROOT, "db.ts")),
    silent("a file outside the working directory", SCHEMA_MEMO, join(ROOT, "../db.ts")),
    ...["src/db.test.ts", "scripts/seed.ts", "src/generated/db.ts", "src/testing/world.ts", "src/db.tsx", "src/client/db.ts", "src/react-app/db.ts", "tools/db.ts", "vitest.config.ts", "vitest.setup.ts"].map((path) => silent(path, SCHEMA_MEMO, inWorker(path))),

    silent("a memo of a factory", `export function store(db: D1Database) { let ready: Promise<unknown> | null = null; return async () => { ready ??= ${START}; await ready; }; }`),
    silent("a field of a Durable Object", `export class Room extends DurableObject { #ready: Promise<unknown> | null = null; async ensure(db: D1Database) { this.#ready ??= ${START}; await this.#ready; } }`),
    silent("started while the module loads", `const ready: Promise<unknown> = ${START};\nexport async function ensure() { await ready; }`),
    silent("an imported object", `import { state } from "./state";\nexport async function ensure(db: D1Database) { state.ready ??= ${START}.catch(fail); await state.ready; }`),

    silent("pure computation", memo("digest(TABLE)", "async function digest(text: string) { return crypto.subtle.digest('SHA-256', encode(text)); }\n")),
    silent("a dynamic import", memo('import("./heavy").then((module) => module.default)')),
    silent("a client that a dynamic import makes", memo('import("./client").then(({ createClient }) => createClient(env))')),
    silent("a client class that a dynamic import makes", memo('import("./client").then(({ Client }) => new Client(env))')),
    silent("an unrelated registered callback", memo("pure()", 'async function pure() { register(() => fetch("https://a.example")); return 2; }\n')),
    silent("an opaque callback consumer", memo("retry(() => setup(db))", 'import { retry } from "./retry";\nasync function setup(db: D1Database) { await db.exec(TABLES); }\n')),
    silent("an ignored fetch", memo("pure()", 'async function pure() { fetch("https://a.example"); return 2; }\n')),
    silent("a separate background task", memo("pure(ctx)", 'async function pure(ctx: ExecutionContext) { ctx.waitUntil(fetch("https://a.example")); return 2; }\n').replace("env: Env", "ctx: ExecutionContext")),
    silent("synchronous Durable Object SQL", memo("count(sql)", 'async function count(sql: SqlStorage) { return sql.exec("SELECT COUNT(*) FROM orders").one(); }\n').replace("db: D1Database", "sql: SqlStorage")),
    silent("a detached fetch", memo("pure()", 'async function pure() { void fetch("https://a.example"); return 2; }\n')),
    silent("an unrelated fetch method", memo('env.BACKEND.fetch("key")').replace("env: Env", "env: { BACKEND: { fetch(key: string): string } }")),
    silent("a shadowed Cache API", memo('caches.default.match("key")', 'const caches = { default: { match: someLookup } };\n')),
    silent("a timer", memo("new Promise((resolve) => setTimeout(resolve, 10))")),
    silent("an imported function that shows no I/O", memo("load(options)", 'import { load } from "./load";\n')),
    silent("a setting from env", memo("sign(env.SECRET)", 'import { sign } from "./sign";\n')),
    silent("process.env", memo("sign(process.env, process.env.trim())", 'import { sign } from "./sign";\n')),
    silent("a method of env itself", memo("sign(env.get('SECRET'))", 'import { sign } from "./sign";\n')),
    silent("text that is no SQL", memo('translate("Create a table of prices", "Select a city")', 'import { translate } from "./text";\n')),
    silent("a function that calls itself", memo("walk(1)", "async function walk(n: number): Promise<number> { return n > 9 ? n : walk(n + 1); }\n")),
    silent("a value of unknown type", `let client: Client | null = null;\nexport async function connect(env: Env) { client ??= createDatabase(env); return client; }`),
    silent("a number beside a promise", `const state: { at: number; ready: Promise<unknown> | null } = { at: 0, ready: null };\nexport function touch(db: D1Database) { if (state.at === 0) { state.at = clock(db); } return state.at; }`),

    silent("only checked", `${LET}export function refresh(db: D1Database) { if (ready !== null) return; const task = ${START}.finally(() => { ready = null; }); ready = task; void task; }`),
    silent("only given to waitUntil", `${LET}export async function refresh(ctx: ExecutionContext, db: D1Database) { ready ??= ${START}; await ctx.waitUntil(ready); }`),
    silent("an opaque helper receives the promise", `${LET}export async function ensure(db: D1Database) { ready ??= ${START}; await withTimeout(ready, 500); }`),
    silent("a helper named like waitUntil receives the promise", `import { waitUntilSettled } from "./wait";\n${LET}export async function ensure(db: D1Database) { ready ??= ${START}; await waitUntilSettled(ready, 500); }`),
    silent("a local Promise object accepts the promise", `${LET}export async function ensure(db: D1Database) { const Promise = { all: (_items: unknown[]) => 1 }; ready ??= ${START}; return Promise.all([ready]); }`),
    silent("the starter waits for its own work", `${LET}export async function refresh(db: D1Database) { if (ready !== null) return; const task = ${START}; ready = task; await task; }`),
    silent("written on every run before it is awaited", `${LET}export async function save(db: D1Database) { ready = ${START}; await ready; }`),
    silent("a set that is drained", `const pending = new Set<Promise<unknown>>();\nexport function later(db: D1Database) { pending.add(${START}); }\nexport async function drain() { await Promise.all(pending); }`),
    silent("a map of sets that are drained", `const writes = new Map<string, Set<Promise<unknown>>>();\nexport function later(db: D1Database, id: string) { const pending = writes.get(id) ?? new Set(); pending.add(${START}); writes.set(id, pending); }\nexport async function drain(id: string) { const pending = writes.get(id); await Promise.all(pending ?? []); }`),
    silent("a different literal map entry is awaited", `${MAP}${LOAD}export function begin() { running.set("one", load("one")); }\nexport async function read() { return await running.get("two"); }`),
    silent("distinct object keys", `const first = {}; const second = { ...first }; const running = new Map<object, Promise<string>>();\n${LOAD}export function begin() { running.set(first, load("one")); }\nexport function read() { return running.get(second); }`),
    silent("distinct symbols with the same description", `const first = Symbol("one"); const second = Symbol("one"); const running = new Map<symbol, Promise<string>>();\n${LOAD}export function begin() { running.set(first, load("one")); }\nexport function read() { return running.get(second); }`),
    silent("numeric map keys differ from equivalent string keys", `const running = new Map<string | number, Promise<string>>();\n${LOAD}export function begin() { running.set(1, load("one")); }\nexport async function read() { return await running.get("1"); }`),
    silent("an ordinary Map keyed by a Request", `const running = new Map<Request, Promise<string>>();\n${LOAD}export function read(request: Request) { const known = running.get(request) ?? load(request.url); running.set(request, known); return known; }`),
    silent("another part is awaited", `const state: { queue: Promise<unknown> | null; ready: Promise<unknown> | null } = { queue: null, ready: null };\n${LOAD}export async function start(id: string) { state.ready ??= load(id); await state.queue; }`),
    silent("another variable is awaited", `${LET}let other: Promise<unknown> | null = null;\nexport async function ensure(db: D1Database) { ready ??= ${START}; await other; }`),
    ...["request", "ctx", "c.executionCtx", "event", "incoming"].map((key) =>
      silent(`keyed by ${key}`, `const users = new WeakMap<object, Promise<string>>();\n${LOAD}export async function userOf(c: Context, ctx: Context, request: Request, event: RequestEvent, incoming: Headers) { const known = users.get(${key}); if (known) return known; const user = load("me"); users.set(${key}, user); return user; }`)),
    silent("a lock without I/O of its own", "const chains = new Map<string, Promise<void>>();\nexport async function withLock(room: string, task: () => Promise<void>) { const previous = chains.get(room) ?? Promise.resolve(); const gate = Promise.withResolvers<void>(); chains.set(room, both(previous, gate.promise)); await previous; await task(); gate.resolve(); }\nasync function both(a: Promise<void>, b: Promise<void>) { await a; await b; }"),

    silent("also given to waitUntil", `${MAP}${LOAD}export async function read(id: string, ctx: ExecutionContext) { const known = running.get(id); if (known) return known; const text = load(id); running.set(id, text); ctx.waitUntil(text); return text; }`),
    silent("an immutable alias of the invocation context", `${LET}export function ensure(db: D1Database, ctx: ExecutionContext) { const retained = ctx; ready ??= ${START}; retained.waitUntil(ready); return ready; }`),
    silent("the variable given to waitUntil", `${LET}export async function ensure(db: D1Database, ctx: ExecutionContext) { ready ??= ${START}; if (ctx) { ctx.waitUntil(ready); } await ready; }`),
    silent("given to waitUntil and awaited in the same branch", `${LET}export async function ensure(db: D1Database, ctx: ExecutionContext) { if (stale()) { ready ??= ${START}; ctx.waitUntil(ready); await ready; } }`),
    silent("a map in an object of this file", `${LET}async function find(id: string) { return state.items.get(id); }\nexport async function read(id: string) { ready ??= find(id); return ready; }`),
    ...["function refresh(db: D1Database) {", "const refresh = (db: D1Database) => {"].map((head) =>
      silent(`a function that is only given to waitUntil: ${head}`, `${LET}export function handle(db: D1Database, ctx: ExecutionContext) { ctx.waitUntil(refresh(db)); return answer(); }\n${head} ready ??= ${START}; return ready; }`)),
    silent("a function of this file that does no I/O with what it is given", memo("key(env, db)", "async function key(env: Env, db: unknown) { return crypto.subtle.importKey('raw', encode(env.SECRET), HMAC, false, ['sign']); }\n")),
    silent("a function of this file with the name of a query", memo('seedState("SELECT id FROM a")', "async function seedState(text: string) { return crypto.subtle.digest('SHA-256', encode(text)); }\n")),
    silent("an imported function that makes a schema", memo("createSchema([ORDERS])", 'import { createSchema } from "./graphql/create-schema";\n')),
    silent("an imported function that parses env", memo("parseConfig(env)", 'import { parseConfig } from "./parse-config";\n')),
    silent("handed to the context of an exported handler", `${LET}export default { async fetch(request, env, ctx) { if (ready === null) { ready = ${START.replace("db.", "env.DB.")}; ctx.waitUntil(ready); } return answer(await ready); } } satisfies ExportedHandler<Env>;`),
    silent("handed to the context of an entrypoint", `${LET}export class Api extends WorkerEntrypoint { async read() { if (ready === null) { ready = fetch("https://a.example"); this.ctx.waitUntil(ready); } return await ready; } }`),
    silent("handed to a part of the context", `${LET}export async function read(ctx: Pick<ExecutionContext, "waitUntil">) { if (ready === null) { ready = fetch("https://a.example"); ctx.waitUntil(ready); } return await ready; }`),
    silent("handed over after a catch", `import { waitUntil } from "cloudflare:workers";\n${LET}export async function read(db: D1Database) { if (ready === null) { ready = ${START}; waitUntil(ready.catch(() => undefined)); } return await ready; }`),
    silent("handed over in a combinator", `import { after } from "next/server";\n${LET}export async function read(db: D1Database) { if (ready === null) { ready = ${START}; after(Promise.allSettled([ready])); } return await ready; }`),
    silent("handed to a context with props", `${LET}export async function read(db: D1Database, ctx: ExecutionContext<Props>) { if (ready === null) { ready = ${START}; ctx.waitUntil(ready); } return await ready; }`),
    silent("a text setting", memo("origins(env)", 'async function origins(env: Env) { return env.ALLOWED_ORIGINS.split(","); }\n')),
    silent("a Durable Object id", memo("limiter(env)", 'async function limiter(env: Env) { return env.LIMITER.idFromName("all"); }\n')),
    silent("an imported factory", memo("stores(env)", 'async function stores(env: Env) { const { createRepositories } = await import("./repositories"); return createRepositories(env.DB); }\n')),
    silent("stored after a condition waited for it", `${MAP}${LOAD}export async function read(id: string) { const known = running.get(id); if (known) return known; const text = load(id); if ((await text) === "") return null; running.set(id, text); return text; }`),
    silent("handed to Hono's execution context", `${LET}app.get("/", async (c) => { if (ready === null) { ready = fetch("https://a.example"); c.executionCtx.waitUntil(ready); } return c.json(await ready); });`),
    silent("stored inside an imported waitUntil", `import { waitUntil } from "cloudflare:workers";\n${LET}export async function read() { if (!ready) { waitUntil((ready = fetch("https://a.example").finally(() => { ready = null; }))); } return await ready; }`),
    silent("a WeakMap keyed by a connection of the request", `const flags = new WeakMap<PostgresJsDatabase, Promise<unknown>>();\nexport function read(db: PostgresJsDatabase) { const known = flags.get(db); if (known) return known; const found = find(db); flags.set(db, found); return found; }\nasync function find(db: PostgresJsDatabase) { return await db.select().from(FLAGS); }`),
    silent("a lookup of pure work by database", "const ids = new WeakMap<D1Database, Promise<string>>();\nasync function make() { return crypto.randomUUID(); }\nexport async function idOf(db: D1Database) { let id = ids.get(db); if (!id) { id = make(); ids.set(db, id); } return await id; }"),
    silent("stored after a member of its result was read", `${MAP}export async function read(db: D1Database, id: string) { const known = running.get(id); if (known) return known; const query = ${START}; const rows = (await query).results; running.set(id, query); return rows; }`),
    silent("stored by its own callback", `${MAP}${LOAD}export async function read(id: string) { const known = running.get(id); if (known) return known; const text = load(id); void text.then(() => { running.set(id, text); }); return text; }`),
    silent("a Drizzle fragment", memo("text()", 'import { sql } from "drizzle-orm";\nasync function text() { return sql`SELECT id FROM a`; }\n')),
    silent("a prompt that starts like a query", memo("text()", 'import { dedent } from "./text";\nasync function text() { return dedent`Select the best offer from the list`; }\n')),
    silent("a key helper of a database package", memo("seal(key)", 'import { importFieldKey } from "@acme/db";\nasync function seal(raw: Uint8Array) { return importFieldKey(raw); }\n')),
    silent("a statement that is only prepared", memo('Promise.resolve(db.prepare("SELECT id FROM a").bind(1))')),
    silent("a driver that answers at once", memo('Promise.resolve(driver.prepare("SELECT id FROM a").all())')),
    silent("a local tag that only makes text", memo("text()", "const sql = (parts: TemplateStringsArray) => parts.join('');\nasync function text() { return sql`SELECT id FROM a`; }\n")),
    silent("handed to an imported deferral", `import { deferWrites } from "./defer-writes";\n${LET}export async function refresh(db: D1Database) { if (ready !== null) return ready; const task = ${START}; ready = task; deferWrites("refresh", async () => { await task; }); return task; }`),
    silent("handed to after", `import { after } from "next/server";\n${LET}export async function refresh(db: D1Database) { if (ready !== null) return ready; const task = ${START}; ready = task; after(() => task); return task; }`),
    silent("stored after a caught failure", `${MAP}${LOAD}export async function read(id: string) { const known = running.get(id); if (known) return known; const text = load(id); try { check(await text); } catch (error) { report(error); } running.set(id, text); return text; }`),
    silent("stored after all work settled", `${MAP}${LOAD}export async function read(id: string, other: Promise<void>) { const known = running.get(id); if (known) return known; const text = load(id); await Promise.allSettled([text, other]); running.set(id, text); return text; }`),
    silent("a value that was awaited first", `${MAP}${LOAD}export async function read(id: string) { const known = running.get(id); if (known) return known; running.set(id, Promise.resolve(await load(id))); return (await running.get(id)) ?? ""; }`),
    silent("a map entry written on every run before it is awaited", `${MAP}${LOAD}export async function read(id: string) { if (running.has(id)) return null; running.set(id, load(id)); try { return await running.get(id); } finally { running.delete(id); } }`),

    silent("given to a function of this file that passes it to waitUntil", `${MAP}${LOAD}export async function read(id: string, ctx: ExecutionContext) { const known = running.get(id); if (known) return known; const text = load(id); running.set(id, text); hold(ctx, text.catch(log)); return text; }\nfunction hold(ctx: ExecutionContext, work: Promise<unknown>) { pass(ctx, work); }\nfunction pass(ctx: ExecutionContext, work: Promise<unknown>) { ctx.waitUntil(work); }`),
    silent("given to the OpenNext Worker execution context", `import { getCloudflareContext } from "@opennextjs/cloudflare";\n${MAP}${LOAD}export async function read(id: string) { const known = running.get(id); if (known) return known; const text = load(id); running.set(id, text); hold(text); return text; }\nfunction hold(work: Promise<unknown>) { getCloudflareContext().ctx.waitUntil(work); }`),
    silent("a destructured OpenNext context", `import { getCloudflareContext } from "@opennextjs/cloudflare";\n${LET}export async function ensure(db: D1Database) { const { ctx: retained } = await getCloudflareContext({ async: true }); ready ??= ${START}; retained.waitUntil(ready); return ready; }`),
    silent("started and given to waitUntil in a branch that returns", `${LET}export async function show(db: D1Database, ctx: ExecutionContext) { if (cache !== undefined) { ready = ${START}; ctx.waitUntil(ready); return cache; } await ready; return cache; }`),
    silent("awaited before it is stored", `${MAP}${LOAD}export async function read(id: string, ctx: ExecutionContext) { const known = running.get(id); if (known) return known; const text = load(id); await text; running.set(id, text); return text; }`),
    silent("awaited in a try before it is stored", `${MAP}${LOAD}export async function read(id: string, ctx: ExecutionContext) { const known = running.get(id); if (known) return known; const text = load(id); try { await text; } catch { return ""; } running.set(id, text); return text; }`),
    ...["drizzle(env.DB)", "createAuth(drizzleAdapter(env.DB))", "new Repository(env.DB)", "createAuth(new Repository(env.DB))"].map((client) =>
      silent(`a client that is only made: ${client}`, memo(`getCloudflareContext({ async: true }).then(({ env }) => ${client})`))),

    silent("use client", `"use client";\n${SCHEMA_MEMO}`),
    silent("a React hook", `import { useEffect } from "react";\n${SCHEMA_MEMO}`),
    ...["window.setTimeout(run)", "document.cookie", "localStorage.length", "navigator.onLine", "location.href", "history.length", "indexedDB.open(NAME)", 'addEventListener("popstate", run)'].map((use) => silent(use, `${SCHEMA_MEMO}\nexport function other() { return ${use}; }`)),
    silent("a relative URL", `${MAP}async function load(id: string) { const r = await fetch(\`/api/\${id}\`); return r.text(); }\nexport async function read(id: string) { const known = running.get(id); if (known) return known; const text = load(id); running.set(id, text); return text; }`),
    silent("a relative URL in a constant", memo("fetch(URL)", 'const URL = "/api/a";\n')),
    silent("a script", `#!/usr/bin/env node\n${SCHEMA_MEMO}`),
    silent("a Node server", `import { createServer } from "node:http";\n${SCHEMA_MEMO}\ncreateServer(answer).listen(8080);`),
    ...['import { serve } from "@hono/node-server";', "Bun.serve({ fetch: app.fetch });", "run(process.argv);", 'import { argv } from "node:process";', "const API = import.meta.env.VITE_API_URL;"].map((line) => silent(`not a Worker: ${line}`, `${line}\n${SCHEMA_MEMO}`)),
    silent("code that runs on Google Cloud", memo('fetch("http://metadata.google.internal/token")')),
    silent("fetch as a prefix is no evidence of a network call", memo("fetchTheme(theme)", 'import { fetchTheme } from "./theme";\n')),
    silent("a cache-related name is no evidence of a database handle", memo("load(store)", 'import { load } from "./load";\nconst store = new MemoryStore();\n')),
    silent("a store that another module opens without visible I/O", memo("(async () => { const s = await store(); await seed(s); })()", 'import { store } from "./store";\nimport { seed } from "./seed";\n')),
    silent("a Worker environment setting passed to WebCrypto", memo("once(env)", 'async function once(env: Env) { return crypto.subtle.importKey("raw", new TextEncoder().encode(env.SESSION_SECRET), HMAC, false, ["sign"]); }\n')),
    silent("a WebAssembly import configured by an environment setting", memo("once(env)", 'import wasm from "./resvg.wasm";\nasync function once(env: Env) { return WebAssembly.instantiate(wasm, { env: { scale: Number(env.SCALE) } }); }\n')),
  ],
  invalid: [
    reported("a schema memo", SCHEMA_MEMO, "ready ??="),
    reported("wrangler.json", SCHEMA_MEMO, "ready ??=", join(ROOT, "json/src/db.ts")),
    reported("wrangler.toml", SCHEMA_MEMO, "ready ??=", join(ROOT, "toml/db.ts")),
    reported("reset in the promise", memo(`${START}.catch((error: unknown) => { ready = null; throw error; })`), "ready ??="),
    reported("an async function in place", memo("(async () => { await db.batch(TABLES.map((sql) => db.prepare(sql))); })()"), "ready ??="),
    reported("an executed prepared statement", memo('db.prepare("SELECT id FROM a").first()'), "ready ??="),
    reported("a function of this file", memo("setup(db)", "async function setup(db: D1Database) { await createAll(db); }\nconst createAll = async (db: D1Database) => { await db.exec(TABLES); };\n"), "ready ??="),
    reported("a callback in the stored promise chain", memo("Promise.resolve().then(() => setup(db))", "async function setup(db: D1Database) { await db.exec(TABLES); }\n"), "ready ??="),
    reported("a same-file function called through an alias", memo("start()", 'async function load() { return fetch("https://a.example"); }\nconst start = load;\n'), "ready ??="),
    reported("an unannotated memo of a typed storage binding", 'let ready; export function ensure(bucket: R2Bucket) { ready ??= bucket.get("catalog"); return ready; }', "ready ??="),
    reported("a function that returns a promise", `const state: { ready?: Load } = {};\nfunction load(): Promise<string> { return fetch("https://a.example").then((r) => r.text()); }\nexport async function read() { state.ready ??= load(); return state.ready; }`, "state.ready ??="),
    reported("an imported function of a database module", memo("runAll(TABLES)", 'import { runAll } from "../db";\n'), "ready ??="),
    reported("a store made with the database", `${LET}export async function open(db: D1Database) { const store = new Store(db); ready ??= store.create(); await ready; return store; }`, "ready ??="),
    reported("a binding on env", memo('env.CACHE.get("key")'), "ready ??="),
    reported("a SQL tag", memo("setup()", "async function setup() { await query()`CREATE TABLE IF NOT EXISTS a (id)`; }\n"), "ready ??="),
    reported("a SQL tag with unknown text", memo("setup()", 'import { sql } from "postgres";\nasync function setup() { await sql`${TABLE}`; }\n'), "ready ??="),
    reported("a database by its type", `${LET}export async function ensure(source: D1Database) { ready ??= load(source); await ready; }`, "ready ??="),
    reported("returned from a one-line function", `${LET}export async function ensure(db: D1Database) { return (ready ??= ${START}); }`, "ready ??="),
    reported("awaited in a later callback", `${LET}export function ensure(db: D1Database) { ready = ${START}; return async () => { await ready; }; }`, "ready ="),
    reported("written from a local copy and then awaited", `${LET}export async function ensure(db: D1Database) { const pending = ready ?? ${START}; ready = pending; await ready; }`, "ready = pending"),
    reported("a time limit around the wait", `${LET}export async function ensure(db: D1Database) { ready ??= ${START}; await Promise.race([ready, timeout(500)]); }`, "ready ??="),
    reported("a native promise combinator returned by the waiter", `${LET}export function ensure(db: D1Database) { ready ??= ${START}; return Promise.allSettled([ready]); }`, "ready ??="),
    reported("a step after the wait", `${LET}export function ensure(db: D1Database) { ready ??= ${START}; return ready.then(() => true); }`, "ready ??="),
    reported("returned by an arrow function", `${LET}export const ensure = (db: D1Database) => (ready ??= ${START});`, "ready ??="),
    reported("a write in the opposite branch cannot dominate the read", `${LET}export async function ensure(db: D1Database) { if (fresh()) ready = ${START}; else return ready; }`, "ready = db"),
    reported("waiting in the opposite branch does not settle the stored promise", `${MAP}${LOAD}export async function begin(id: string) { const pending = load(id); if (fresh()) await pending; else { running.set(id, pending); } } export function read(id: string) { return running.get(id); }`, "running.set"),
    reported("an early return and a plain assignment", `${LET}export async function ensure(db: D1Database) { if (ready) return ready; ready = ${START}; return ready; }`, "ready = db"),
    reported("a local copy", `${LET}export async function ensure(db: D1Database) { const pending = ready ?? ${START}; ready = pending; try { await pending; } catch (error) { if (ready === pending) ready = null; throw error; } }`, "ready = pending"),
    reported("a chain on the last one", `${LET}export async function save(db: D1Database) { ready = (ready ?? Promise.resolve()).then(() => ${START}); await ready; }`, "ready = (ready"),
    reported("a map", `${MAP}${LOAD}export async function read(id: string) { const known = running.get(id); if (known !== undefined) return known; const text = load(id); running.set(id, text); return text; }`, "running.set"),
    reported("the same static map key with set options", `${MAP}${LOAD}const ID = "one";\nexport function begin() { running.set(ID, load(ID), { ttl: 5000 }); }\nexport async function read() { return await running.get("one"); }`, "running.set"),
    reported("a dynamic key may refer to a promise started under another dynamic key", `${MAP}${LOAD}export async function next(id: string, previous: string) { running.set(id, load(id)); return await running.get(previous); }`, "running.set"),
    reported("a dynamic key may be the same as a literal key", `${MAP}${LOAD}export function begin(id: string) { running.set(id, load(id)); }\nexport async function read() { return await running.get("two"); }`, "running.set"),
    reported("an exported helper in a server module awaits the promise", `${MAP}${LOAD}export async function whenSettled(id: string) { await running.get(id); }\nexport function start(id: string) { if (running.has(id)) return; running.set(id, load(id)); }`, "running.set"),
    reported("a reusable request ID is a shared key", `${MAP}${LOAD}export function read(requestId: string, id: string) { const known = running.get(requestId) ?? load(id); running.set(requestId, known); return known; }`, "running.set"),
    reported("aliases of the same module object key", `const key = {}; const alias = key; const running = new WeakMap<object, Promise<string>>();\n${LOAD}export function begin() { const shared = key; running.set(shared, load("one")); }\nexport function read() { return running.get(alias); }`, "running.set"),
    reported("registry symbols with the same key may be shared", `const first = Symbol.for("one"); const second = Symbol.for("one"); const running = new Map<symbol, Promise<string>>();\n${LOAD}export function begin() { running.set(first, load("one")); }\nexport function read() { return running.get(second); }`, "running.set"),
    reported("a Request object kept at module scope", `const request = new Request("https://a.example"); const running = new Map<Request, Promise<string>>();\n${LOAD}export function begin() { running.set(request, load("one")); }\nexport function read() { return running.get(request); }`, "running.set"),
    reported("a map filled through a let", `${MAP}${LOAD}export async function read(id: string) { let text = running.get(id); if (text === undefined) { text = load(id); running.set(id, text); } return await text; }`, "running.set"),
    reported("a WeakMap of the database", `const made = new WeakMap<D1Database, Promise<unknown>>();\nexport async function ensure(db: D1Database) { const known = made.get(db); if (known) return known; const run = ${START}; made.set(db, run); return run; }`, "made.set"),
    reported("a map in a map", `const made = new WeakMap<D1Database, Map<string, Promise<void>>>();\nexport async function ensure(db: D1Database, name: string) { const byName = made.get(db) ?? new Map<string, Promise<void>>(); made.set(db, byName); const pending = byName.get(name) ?? new Writer(db).create(name); byName.set(name, pending); await pending; }`, "byName.set"),
    reported("an object in a map, with an age limit", `const runs = new Map<string, { at: number; run: Promise<string> }>();\n${LOAD}export function read(id: string) { const known = runs.get(id); if (known && Date.now() - known.at < 9) return known.run; const run = load(id); runs.set(id, { at: Date.now(), run }); return run; }`, "runs.set"),
    reported("an object with the promise, taken apart", `let pending: { id: string; text: Promise<string> } | null = null;\n${LOAD}export async function read(id: string) { if (pending?.id !== id) { pending = { id, text: load(id) }; } const { text } = pending; return await text; }`, "pending = {"),
    reported("a property", `const TABLE: { ready: Promise<unknown> | undefined } = { ready: undefined };\nexport async function ensure(db: D1Database) { TABLE.ready ??= ${START}.catch(fail); await TABLE.ready; }`, "TABLE.ready ??="),
    reported("a method of the class", `${LET}class Log { #db: D1Database = getDB(); async ensure() { ready ??= this.#add(); return ready; } async #add() { await this.#db.exec(ADD); } }`, "ready ??="),
    reported("one report for each variable", `${LET}export async function ensure(db: D1Database) { ready ??= ${START}; await ready; }\nexport async function again(db: D1Database) { if (!ready) { ready = ${START}; } return ready; }`, "ready ??="),
    reported("a wait in another function that is used", `${MAP}${LOAD}export async function handle(id: string) { return (await joined(id)) ?? start(id); }\nasync function joined(id: string) { return running.get(id); }\nfunction start(id: string) { const text = load(id); running.set(id, text); return text; }`, "running.set"),
    reported("awaited in the branch without waitUntil", `${LET}export async function show(db: D1Database, ctx: ExecutionContext) { ready ??= ${START}; if (cache === undefined) await ready; else ctx.waitUntil(ready); return cache; }`, "ready ??="),
    reported("waitUntil only in a branch that returns", `${LET}export async function show(db: D1Database, ctx: ExecutionContext) { ready ??= ${START}; if (cache !== undefined) { ctx.waitUntil(ready); return cache; } await ready; return cache; }`, "ready ??="),
    ...["ready = null", "running.delete(id)"].map((reset) => reported(`waitUntil gets a callback with only ${reset}`, `${MAP}${SCHEMA_MEMO}\nexport function clear(ctx: ExecutionContext, id: string) { ctx.waitUntil(other().then(() => { ${reset}; })); }`, "ready ??=")),
    reported("a function of this file that doesn't keep it alive", `${MAP}${LOAD}export async function read(id: string, ctx: ExecutionContext) { const known = running.get(id); if (known) return known; const text = load(id); running.set(id, text); detach(text); return text; }\nfunction detach(work: Promise<unknown>) { work.catch(log); }`, "running.set"),
    reported("another argument is passed to waitUntil", `${MAP}${LOAD}export async function read(id: string, ctx: ExecutionContext) { const known = running.get(id); if (known) return known; const text = load(id); running.set(id, text); hold(ctx, text, id); return text; }\nfunction hold(ctx: ExecutionContext, work: Promise<unknown>, id: string) { ctx.waitUntil(log(id)); }`, "running.set"),
    reported("awaited only after it is stored", `${MAP}${LOAD}export async function read(id: string, ctx: ExecutionContext) { const known = running.get(id); if (known) return known; const text = load(id); running.set(id, text); await text; return text; }`, "running.set"),
    reported("awaited only on some runs before it is stored", `${MAP}${LOAD}export async function read(id: string, ctx: ExecutionContext) { const known = running.get(id); if (known) return known; const text = load(id); if (id === "") { await text; } running.set(id, text); return text; }`, "running.set"),
    reported("a client that is made and used", memo("getCloudflareContext({ async: true }).then(({ env }) => drizzle(env.DB).run(TABLE))"), "ready ??="),
    reported("an exported function that waits or starts", `${MAP}${LOAD}export async function read(id: string) { const known = running.get(id); if (known) return known; return start(id); }\nfunction start(id: string) { const text = load(id); running.set(id, text); return text; }`, "running.set"),
    reported("something else is given to waitUntil", `${LET}export async function ensure(db: D1Database, ctx: ExecutionContext) { ready ??= ${START}; ctx.waitUntil(log("start")); await ready; }`, "ready ??="),
    reported("waitUntil in a different producer", `${SCHEMA_MEMO}\nexport function retain(ctx: ExecutionContext) { if (ready) ctx.waitUntil(ready); }`, "ready ??="),
    reported("a waitUntil method on an arbitrary receiver", `${LET}export async function ensure(db: D1Database, other: Logger) { ready ??= ${START}; other.waitUntil(ready); await ready; }`, "ready ??="),
    reported("an optional waitUntil", `${LET}export async function ensure(db: D1Database, ctx?: ExecutionContext) { ready ??= ${START}; ctx?.waitUntil(ready); await ready; }`, "ready ??="),
    reported("an optional context guard can skip handoff", `${LET}export async function ensure(db: D1Database, ctx?: ExecutionContext) { ready ??= ${START}; if (ctx) { ctx.waitUntil(ready); } await ready; }`, "ready ??="),
    reported("a helper gets a context from another invocation", `declare const stale: ExecutionContext;\n${LET}export async function ensure(db: D1Database) { ready ??= ${START}; hold(stale, ready); await ready; }\nfunction hold(ctx: ExecutionContext, work: Promise<unknown>) { ctx.waitUntil(work); }`, "ready ??="),
    reported("a handoff after suspension", `${LET}export async function ensure(db: D1Database, ctx: ExecutionContext) { ready ??= ${START}; await barrier(); ctx.waitUntil(ready); await ready; }`, "ready ??="),
    reported("a helper that conditionally forwards to waitUntil", `${LET}export async function ensure(db: D1Database, ctx: ExecutionContext) { ready ??= ${START}; hold(ctx, ready); await ready; }\nfunction hold(ctx: ExecutionContext, work: Promise<unknown>) { if (flag()) ctx.waitUntil(work); }`, "ready ??="),
    reported("a different property is passed to waitUntil", `const state: { other?: Promise<unknown>; ready?: Promise<unknown> } = {};\nexport async function ensure(db: D1Database, ctx: ExecutionContext) { state.ready ??= ${START}; ctx.waitUntil(state.other); await state.ready; }`, "state.ready ??="),
    reported("an unrelated scheduling helper", `import { detach } from "./detach";\n${LET}export async function ensure(db: D1Database) { ready ??= ${START}; detach(ready); await ready; }`, "ready ??="),
    reported("a replacement may be overwritten by another request before it is awaited", `${LET}export async function save(db: D1Database) { ready = ${START}; await barrier(); await ready; }`, "ready ="),
    reported("an async loop can suspend before a read of the shared slot", `${LET}export async function save(db: D1Database) { ready = ${START}; for await (const item of items) { observe(item); } await ready; }`, "ready ="),
    reported("a reassignable promise may be pending even after an earlier await", `${MAP}${LOAD}export async function read(id: string) { const known = running.get(id); if (known) return known; let text = load(id); await text; text = load(id); running.set(id, text); return text; }`, "running.set"),
    reported("a comment mentioning argv", `// The caller can select this in argv.\n${SCHEMA_MEMO}`, "ready ??="),
    reported("a relative URL on a Worker service binding", memo('env.SERVICE.fetch("/list")'), "ready ??="),
    reported("an unannotated memo of a typed service binding", 'let ready; export function ensure(env: { BACKEND: Fetcher }) { ready ??= env.BACKEND.fetch("/data"); return ready; }', "ready ??="),
    reported("a Cache API lookup", 'let ready; export function ensure(request: Request) { ready ??= caches.default.match(request); return ready; }', "ready ??="),
    reported("an alias of the default cache", 'let ready; export function ensure(request: Request) { const cache = caches.default; ready ??= cache.match(request); return ready; }', "ready ??="),
    reported("a compatibility import on a Worker", `import { createServer } from "node:http"; createServer(answer);\n${SCHEMA_MEMO}`, "ready ??="),
    reported("the Worker Node HTTP bridge", `import { createServer } from "node:http"; import { httpServerHandler } from "cloudflare:node"; createServer(answer).listen(8080); export default httpServerHandler({ port: 8080 });\n${SCHEMA_MEMO}`, "ready ??="),
    reported("a Worker navigator property", `${SCHEMA_MEMO}\nexport const userAgent = navigator.userAgent;`, "ready ??="),
    reported("a typeof check for a browser global", `export const isServer = typeof window === "undefined";\n${SCHEMA_MEMO}`, "ready ??="),
    reported("an exported function that this file gives to waitUntil", `${LET}export async function ensure(db: D1Database) { ready ??= ${START}; return ready; }\nexport function warm(db: D1Database, ctx: ExecutionContext) { ctx.waitUntil(ensure(db)); }`, "ready ??="),
    reported("a function given to waitUntil can return unrelated work", `${LET}function ensure(db: D1Database, join: boolean) { ready ??= ${START}; if (join) return ready; return Promise.resolve(null); } export function warm(db: D1Database, ctx: ExecutionContext) { ctx.waitUntil(ensure(db, false)); } export function read() { return ready; }`, "ready ??="),
    reported("a function that is awaited and given to waitUntil", `${LET}function ensure(db: D1Database) { ready ??= ${START}; return ready; }\nexport async function warm(db: D1Database, ctx: ExecutionContext) { ctx.waitUntil(ensure(db)); await ensure(db); }`, "ready ??="),
    reported("another part is written before the wait", `const state: { at: number; ready?: Load } = { at: 0 };\nexport async function ensure(db: D1Database) { state.ready ??= ${START}.catch(fail); state.at = 1; await state.ready; }`, "state.ready ??="),
    reported("stores made with the database for an imported function", memo("fill(db)", 'import { fillAll } from "./fill";\nasync function fill(db: D1Database) { await fillAll({ calls: new CallStore(db) }); }\n'), "ready ??="),
    reported("a deferral that only resets the variable", `import { after } from "next/server";\n${LET}export async function read(db: D1Database) { if (ready === null) { ready = ${START}; after(() => { ready = null; }); } return await ready; }`, "ready = db"),
    reported("a query builder on the database", memo("list(db)", "async function list(db: D1Database) { return await db.select().from(ORDERS); }\n"), "ready ??="),
    reported("imported reads in a native combinator", memo("list(db)", 'import { listA, listB } from "./lists";\nasync function list(db: D1Database) { return await Promise.all([listA(db), listB(db)]); }\n'), "ready ??="),
    reported("a method of a service binding", memo("list(env)", "async function list(env: Env) { return await env.BILLING.listPrices(); }\n"), "ready ??="),
    reported("a client made from a Hyperdrive connection string", memo("list(env)", 'import { Client } from "pg";\nasync function list(env: Env) { const client = new Client({ connectionString: env.HYPERDRIVE.connectionString }); await client.connect(); return 1; }\n'), "ready ??="),
    reported("a prepared statement of a hand-written type", memo('driver.prepare("SELECT id FROM a").bind(1).all()'), "ready ??="),
    reported("a batch of a hand-written type", memo("setup()", "async function setup() { const db = getDB(); await db.batch(TABLES.map((table) => db.prepare(table))); }\n"), "ready ??="),
    reported("a tag that is given to the function", memo("setup(query)", "async function setup(query: SqlTag) { await query`CREATE TABLE IF NOT EXISTS a (id)`; }\n"), "ready ??="),
    reported("a method of a store in this file", memo("new Store(source).create()", "class Store { readonly #db: D1Like; constructor(db: D1Like) { this.#db = db; } async create() { await this.#db.prepare(TABLE).run(); } }\n"), "ready ??="),
    reported("a WeakMap keyed by a database of a hand-written type", `const tables = new WeakMap<PilotDb, Promise<unknown>>();\nexport async function ensure(db: PilotDb) { const pending = tables.get(db) ?? db.batch(TABLES.map((table) => db.prepare(table))); tables.set(db, pending); await pending; }`, "tables.set"),
    reported("a helper that is no deferral", `import { log } from "./log";\n${LET}export async function refresh(db: D1Database) { if (ready !== null) return ready; const task = ${START}; ready = task; log(async () => { await task; }); return task; }`, "ready = task"),
    reported("a client by its type", memo("list(open())", "async function list(api: R2Bucket) { return api.list(); }\n"), "ready ??="),
    reported("a Worker's own event", `${SCHEMA_MEMO}\naddEventListener("fetch", answer);\nsignal.addEventListener("abort", stop);`, "ready ??="),
    reported("a folder of server tools", SCHEMA_MEMO, "ready ??=", inWorker("src/tools/db.ts")),
    reported("a long chain of calls beside it", `${SCHEMA_MEMO}\nexport const app = new Hono()${'.get("/", a)'.repeat(500)};`, "ready ??="),
    reported("keys and types with the names of browser globals", `${SCHEMA_MEMO}\nexport const sizes = { window: 1, get: (state: { document: Navigator }, navigator: string) => [state.document, navigator] };`, "ready ??="),
  ],
});

const LATER = join(ROOT, "later");
ruleTester({ cwd: ROOT }).run("no-cross-request-promise before the wrangler file", rule, { valid: [silent("no Worker yet", SCHEMA_MEMO, join(LATER, "db.ts"))], invalid: [] });
it("adds the wrangler file", () => {
  mkdirSync(LATER);
  writeFileSync(join(LATER, "wrangler.jsonc"), "{}");
});
ruleTester({ cwd: ROOT }).run("no-cross-request-promise after the wrangler file", rule, { valid: [], invalid: [reported("a Worker now", SCHEMA_MEMO, "ready ??=", join(LATER, "db.ts"))] });

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-cross-request-promise"])).resolves.toBeGreaterThan(0);
});
