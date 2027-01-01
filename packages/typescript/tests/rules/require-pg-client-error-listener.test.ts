import rule from "../../src/rules/require-pg-client-error-listener.js";
import { ruleTester } from "./_tester.js";

const FILE = "src/database.ts";
const IMPORT = 'import { Pool } from "pg";\n';
const POOL = `${IMPORT}const pool = new Pool();\n`;
const CHECKOUT = "export const open = async () => { const client = await pool.connect(); return client; };\n";
const IDLE = 'pool.on("error", report);\n';

const silent = (name: string, code: string, filename = FILE) => ({ name, code, filename });
const crash = (name: string, code: string) => ({ name, code, filename: FILE, errors: [{ messageId: "missingListener" }] });

ruleTester().run("require-pg-client-error-listener", rule, {
  valid: [
    silent("listener added on acquire", `${POOL}${IDLE}pool.on("acquire", (client) => client.on("error", report));\n${CHECKOUT}`),
    silent("listener added on connect", `${POOL}pool.on("connect", (client) => { client.addListener("error", report); });\n${CHECKOUT}`),
    silent("named function that gets each client", `${POOL}pool.on("connect", watch);\n${CHECKOUT}`),
    silent("listener that gives each client to a function", `${POOL}pool.on("connect", (client) => { watch(client); });\n${CHECKOUT}`),
    silent("function that gets the pool", `${POOL}watchClients(pool);\n${CHECKOUT}`),
    silent("onConnect option", `${IMPORT}const pool = new Pool({ onConnect: watch });\n${CHECKOUT}`),
    silent("field of the same name in another class", `${IMPORT}class Db { pool = new Pool(); now() { return this.pool.query("SELECT 1"); } }\nclass Cache { pool = createClient(); open() { return this.pool.connect(); } }`),
    silent("listener on the checked-out client", `${POOL}async function open() { const client = await pool.connect(); client.on("error", report); }`),
    silent("pool used only for single queries", `${POOL}${IDLE}export const now = () => pool.query("SELECT now()");`),
    silent("connect of something else", `${POOL}socket.connect(); this.socket.connect(); open().connect();`),
    silent("another pool class", `import { Pool } from "undici";\nimport type { PoolConfig } from "pg";\nconst pool = new Pool(url);\n${CHECKOUT}`),
    silent("local class named like the import", `${IMPORT}function open(Pool: any) { const pool = new Pool(); return pool.connect(); }`),
    silent("pool made in another file", `${IMPORT}export const open = (pool: Pool) => pool.connect();`),
    silent("two pools, the other one is never checked out", `${POOL}const other = new Map(); other.connect();`),
    silent("test file", POOL + CHECKOUT, "src/database.test.ts"),
  ],
  invalid: [
    crash("no listener at all", POOL + CHECKOUT),
    crash("listener for idle clients only", POOL + IDLE + CHECKOUT),
    crash("connect listener that only sets up the session", `${POOL}pool.on("connect", (client) => { void client.query("SET search_path = app"); });\n${CHECKOUT}`),
    crash("callback form", `${POOL}pool.connect((error, client, release) => { client.query("SELECT 1", () => release()); });`),
    crash("renamed import", `import { Pool as PgPool } from "pg";\nconst pool = new PgPool();\n${CHECKOUT}`),
    crash("default import", `import pg from "pg";\nconst pool = new pg.Pool();\n${CHECKOUT}`),
    crash("namespace import", `import * as pg from "pg";\nconst pool = new pg.Pool();\n${CHECKOUT}`),
    crash("class taken from the default import", `import pg from "pg";\nconst { Pool } = pg;\nconst pool = new Pool();\n${CHECKOUT}`),
    crash("pool kept in a field", `${IMPORT}class Store { readonly #pool = new Pool(); open() { return this.#pool.connect(); } }`),
    crash("pool made in the constructor", `${IMPORT}class Store { pool; constructor() { this.pool = new Pool(); } open() { return this.pool.connect(); } }`),
    crash("pool handed to a class in the same file", `${IMPORT}class Store { readonly #pool: Pool; constructor(pool: Pool) { this.#pool = pool; } open() { return this.#pool.connect(); } }\nexport const create = () => new Store(new Pool());`),
    crash("pool handed over as a parameter property", `import pg from "pg";\nclass Store { constructor(private readonly pool: pg.Pool) {} open() { return this.pool.connect(); } }\nexport const create = () => new Store(new pg.Pool());`),
    crash("pool made on first use", `${IMPORT}let pool: Pool | undefined;\nexport const open = () => { pool ??= new Pool(); return pool.connect(); };`),
    crash("pool made on first use behind a typed field", `${IMPORT}class Store { #pool: Pool | null = null; open() { this.#pool ??= create(); return this.#pool.connect(); } }\nconst create = () => new Pool();`),
    crash("only the pool that hands out clients", `${POOL}const reads = new Pool();\nexport const now = () => reads.query("SELECT now()");\n${CHECKOUT}`),
  ],
});
