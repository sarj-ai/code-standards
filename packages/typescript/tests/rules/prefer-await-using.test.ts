import rule from "../../src/rules/prefer-await-using.js";
import { FIXTURES, ruleTester, typed, untyped } from "./_tester.js";

const TESTER = ruleTester({ cwd: FIXTURES });

const TYPES = `
  interface Database extends AsyncDisposable { close(): Promise<void>; reset(): Promise<void>; query(text: string): Promise<number>; onLost(listener: () => void): void }
  interface Lock extends Disposable { release(): void; close(): Promise<void> }
  declare function connect(): Promise<Database>;
  declare function lock(): Lock;
  declare function use(value?: unknown): Promise<void>;
`;
const inFunction = (body: string) => `${TYPES}\nexport async function run(flag: boolean, shared: { database: Database }) {\n${body}\n}`;

const awaited = (resource: string, closer = "close") => [{ messageId: "preferUsing" as const, data: { closer, keyword: "await using", resource } }];

TESTER.run("prefer-await-using", rule, typed({
  valid: [
    { name: "allows the declaration", code: inFunction("await using database = await connect(); await use(database);") },
    { name: "allows a type without a disposer", code: `
      declare function start(): Promise<{ close(): Promise<void> }>;
      declare function use(value: unknown): Promise<void>;
      export async function run() { const client = await start(); try { await use(client); } finally { await client.close(); } }` },
    { name: "allows an unresolved type", code: inFunction("const value: any = await connect(); try { await use(value); } finally { await value.close(); }") },
    { name: "allows a close before more work in the same block", code: inFunction("const database = await connect(); try { await use(database); } finally { await database.close(); } await use();") },
    { name: "allows a catch, whose handler would run after the close", code: inFunction("const database = await connect(); try { await use(database); } catch (error) { await use(error); } finally { await database.close(); }") },
    { name: "allows more cleanup after the close", code: inFunction("const database = await connect(); try { await use(database); } finally { await database.close(); await use(); }") },
    { name: "allows a call that does not close", code: inFunction("const database = await connect(); try { await use(database); } finally { await database.reset(); }") },
    { name: "allows a resource opened by an outer block", code: inFunction("const database = await connect(); if (flag) { try { await use(database); } finally { await database.close(); } }") },
    { name: "allows a parameter", code: `${TYPES} export async function run(database: Database) { try { await use(database); } finally { await database.close(); } }` },
    { name: "allows an alias of a resource that another owner opened", code: inFunction("const database = shared.database; try { await use(database); } finally { await database.close(); }") },
    { name: "allows a reassigned variable", code: inFunction("let database = await connect(); try { database = await connect(); } finally { await database.close(); }") },
    { name: "allows an unawaited close of an asynchronous resource", code: inFunction("const database = await connect(); try { await use(database); } finally { database.close(); }") },
    { name: "allows an awaited close when only the synchronous disposer exists", code: inFunction("const held = lock(); try { await use(held); } finally { await held.close(); }") },
    { name: "allows an early return of the resource", code: inFunction("const database = await connect(); if (flag) return database; try { await use(database); } finally { await database.close(); }") },
    { name: "allows an early return after storing the resource", code: inFunction("const database = await connect(); if (flag) { shared.database = database; return; } try { await use(database); } finally { await database.close(); }") },
    { name: "allows an early return after storing the resource in an earlier statement", code: inFunction("const database = await connect(); if (flag) shared.database = database; if (flag) return; try { await use(database); } finally { await database.close(); }") },
    { name: "allows an early return of a wrapper", code: inFunction("const database = await connect(); const wrapper = { database }; if (flag) return wrapper; try { await use(database); } finally { await database.close(); }") },
    { name: "allows a local symbol whose method calls the global one", code: `
      const dispose: unique symbol = Symbol("own");
      class File { inner!: Disposable; close(): void {} [dispose](): void { this.inner[Symbol.dispose](); } }
      export function run() { const file = new File(); try { file.toString(); } finally { file.close(); } }` },
    { name: "allows an awaited close that returns no promise", code: `
      interface Server extends AsyncDisposable { close(): this }
      declare function listen(): Server;
      export async function run() { const server = listen(); try { await Promise.resolve(); } finally { await server.close(); } }` },
    { name: "allows an optional disposer", code: `
      declare function open(): { close(): Promise<void>; [Symbol.asyncDispose]?(): Promise<void> };
      export async function run() { const file = open(); try { await Promise.resolve(); } finally { await file.close(); } }` },
    { name: "allows a symbol that only shares the name", code: `
      declare const dispose: unique symbol;
      declare function open(): { close(): void; [dispose](): void };
      export function run() { const file = open(); try { file.toString(); } finally { file.close(); } }` },
    { name: "allows browser code", code: `import "react"; ${inFunction("const database = await connect(); try { await use(database); } finally { await database.close(); }")}` },
  ],
  invalid: [
    { name: "reports an awaited close", code: inFunction("const database = await connect(); try { await use(database); } finally { await database.close(); }"), errors: awaited("database") },
    { name: "reports statements between the opening and the try", code: inFunction("const database = await connect(); database.onLost(() => undefined); try { await use(database); } finally { await database.close(); }"), errors: awaited("database") },
    { name: "reports a return inside a callback on the resource", code: inFunction("const database = await connect(); database.onLost(() => { return; }); try { await use(database); } finally { await database.close(); }"), errors: awaited("database") },
    { name: "reports an optional resource", code: inFunction("const database = flag ? await connect() : undefined; try { await use(database); } finally { await database?.close(); }"), errors: awaited("database") },
    { name: "reports a synchronous release", code: inFunction("const held = lock(); try { await use(held); } finally { held.release(); }"), errors: [{ messageId: "preferUsing", data: { closer: "release", keyword: "using", resource: "held" } }] },
    { name: "reports each nested resource", code: inFunction("const outer = await connect(); try { const inner = await connect(); try { await use(inner); } finally { await inner.close(); } } finally { await outer.close(); }"), errors: [...awaited("outer"), ...awaited("inner")] },
    { name: "reports the top level of a module", code: `${TYPES} const database = await connect(); try { await use(database); } finally { await database.close(); }`, errors: awaited("database") },
  ],
}));

TESTER.run("prefer-await-using without types", rule, untyped({
  valid: [{ name: "reports nothing", code: inFunction("const database = await connect(); try { await use(database); } finally { await database.close(); }") }],
  invalid: [],
}));
