import rule from "../../src/rules/require-pg-client-error-listener.js";
import { ruleTester } from "./_tester.js";

const FILE = "src/database.ts";
const IMPORT = 'import { Pool } from "pg";\n';
const CLIENT_IMPORT = 'import { Client } from "pg";\n';
const POOL = `${IMPORT}const pool = new Pool();\n`;
const CLIENT = `${CLIENT_IMPORT}const client = new Client();\n`;
const CHECKOUT = "export const open = async () => { const client = await pool.connect(); return client; };\n";
const CLIENT_CONNECT = "export const open = async () => { await client.connect(); return client; };\n";
const IDLE = 'pool.on("error", report);\n';

const silent = (name: string, code: string, filename = FILE) => ({ name, code, filename });
const crash = (name: string, code: string) => ({ name, code, filename: FILE, errors: [{ messageId: "missingListener" }] });
const clientCrash = (name: string, code: string) => ({ name, code, filename: FILE, errors: [{ messageId: "missingClientListener" }] });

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
    silent("standalone client with error listener via on", `${CLIENT}client.on("error", report);\n${CLIENT_CONNECT}`),
    silent("standalone client with error listener via addListener", `${CLIENT}client.addListener("error", report);\n${CLIENT_CONNECT}`),
    silent("standalone client passed to a helper", `${CLIENT}watchClient(client);\n${CLIENT_CONNECT}`),
    silent("standalone client factory without connect", `${CLIENT_IMPORT}export const create = () => new Client();`),
    silent("standalone client from another package", `import { Client } from "undici";\nimport type { ClientConfig } from "pg";\nconst client = new Client(url);\n${CLIENT_CONNECT}`),
    silent("local class named Client shadows pg import", `${CLIENT_IMPORT}function open(Client: any) { const client = new Client(); return client.connect(); }`),
    silent("standalone client handed to class that listens for error", `${CLIENT_IMPORT}class Runner { readonly #client: Client; constructor(client: Client) { this.#client = client; } open() { this.#client.on("error", report); return this.#client.connect(); } }\nexport const create = () => new Runner(new Client());`),
    silent("standalone client in test file", CLIENT + CLIENT_CONNECT, "src/database.test.ts"),
    silent("watched pool and watched standalone client in same file", `import { Client, Pool } from "pg";\nconst pool = new Pool();\npool.on("acquire", (c) => c.on("error", report));\nexport const checkout = () => pool.connect();\nexport async function migrate() { const client = new Client(); client.on("error", report); await client.connect(); return client; }`),
    silent("watched pool with Client-typed acquire param and watched standalone client", `import { Client, Pool } from "pg";\nconst pool = new Pool();\npool.on("acquire", (c: Client) => c.on("error", report));\nexport const checkout = () => pool.connect();\nexport async function migrate() { const client = new Client(); client.on("error", report); await client.connect(); return client; }`),
    silent("standalone client handed to class that passes field to helper", `${CLIENT_IMPORT}class Runner { readonly #client: Client; constructor(client: Client) { this.#client = client; } open() { watchClient(this.#client); return this.#client.connect(); } }\nexport const create = () => new Runner(new Client());`),
    silent("standalone client field unwrapped in helper call", `${CLIENT_IMPORT}class Runner { #client: Client | null = new Client(); open() { watchClient(this.#client!); return this.#client!.connect(); } }`),
    silent("type-asserted standalone client with listener alongside typed connect", `${CLIENT_IMPORT}const a = new Client() as Client; a.on("error", report); await a.connect(); export const open = (b: Client) => b.connect();`),
  ],
  invalid: [
    crash("no listener at all", POOL + CHECKOUT),
    crash("pool connected directly", `${IMPORT}export const open = () => new Pool().connect();`),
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
    clientCrash("standalone client with no listener", CLIENT + CLIENT_CONNECT),
    clientCrash("standalone client listening only for notice", `${CLIENT}client.on("notice", report);\n${CLIENT_CONNECT}`),
    clientCrash("standalone client via renamed import", `import { Client as PgClient } from "pg";\nconst client = new PgClient();\n${CLIENT_CONNECT}`),
    clientCrash("standalone client via default import", `import pg from "pg";\nconst client = new pg.Client();\n${CLIENT_CONNECT}`),
    clientCrash("standalone client via namespace import", `import * as pg from "pg";\nconst client = new pg.Client();\n${CLIENT_CONNECT}`),
    clientCrash("standalone client destructured from default import", `import pg from "pg";\nconst { Client } = pg;\nconst client = new Client();\n${CLIENT_CONNECT}`),
    clientCrash("standalone client connected directly", `${CLIENT_IMPORT}export const open = () => new Client().connect();`),
    clientCrash("standalone client kept in a field", `${CLIENT_IMPORT}class Runner { readonly #client = new Client(); open() { return this.#client.connect(); } }`),
    clientCrash("standalone client handed to a class in the same file", `${CLIENT_IMPORT}class Runner { readonly #client: Client; constructor(client: Client) { this.#client = client; } open() { return this.#client.connect(); } }\nexport const create = () => new Runner(new Client());`),
    clientCrash("unwatched standalone client alongside watched pool in same file", `import { Client, Pool } from "pg";\nconst pool = new Pool();\npool.on("acquire", (c) => c.on("error", report));\nexport const checkout = () => pool.connect();\nexport async function migrate() { const client = new Client(); await client.connect(); return client; }`),
    clientCrash("unwatched standalone client alongside watched pool with Client-typed acquire param", `import { Client, Pool } from "pg";\nconst pool = new Pool();\npool.on("acquire", (c: Client) => c.on("error", report));\nexport const checkout = () => pool.connect();\nexport async function migrate() { const client = new Client(); await client.connect(); return client; }`),
    clientCrash("type-asserted standalone client without listener", `${CLIENT_IMPORT}const client = new Client() as Client;\n${CLIENT_CONNECT}`),
    crash("unwatched pool alongside watched standalone client in same file", `import { Client, Pool } from "pg";\nconst pool = new Pool();\nexport const checkout = () => pool.connect();\nexport async function migrate() { const client = new Client(); client.on("error", report); await client.connect(); return client; }`),
    clientCrash("only the standalone client without a listener is reported", `${CLIENT}client.on("error", report);\nawait client.connect();\nconst other = new Client();\nawait other.connect();`),
  ],
});
