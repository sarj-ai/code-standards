// vitest: shared-module-graph
import rule from "../../src/rules/prefer-schema-for-api-payload.js";
import { ruleTester } from "./_tester.js";

ruleTester().run("prefer-schema-for-api-payload", rule, {
  valid: [
    {
      name: "a Hono body parsed by a schema",
      code: "import { Hono } from 'hono'; const app = new Hono(); app.post('/a', async (c) => { const body = Schema.safeParse(await c.req.json().catch(() => null)); if (!body.success) return c.text('bad', 400); return c.json(body.data.name); });",
    },
    {
      name: "a Hono body already checked by a validator",
      code: "import { Hono } from 'hono'; const app = new Hono(); app.post('/a', validator, (c) => { const body = c.req.valid('json'); return c.json(body.name); });",
    },
    {
      name: "a Hono body checked by hand",
      code: "import { Hono } from 'hono'; const app = new Hono(); app.post('/a', async (c) => { const body = await c.req.json(); if (typeof body.name !== 'string') return c.text('bad', 400); return c.json(body.name); });",
    },
    {
      name: "a Hono body passed on whole",
      code: "import { Hono } from 'hono'; const app = new Hono(); app.post('/a', async (c) => c.json(await c.req.json()));",
    },
    {
      name: "req.json() of a context that is not Hono's",
      code: "import type { Context } from './context'; async function f(c: Context) { const body = await c.req.json(); return body.name; }",
    },
    {
      name: "req.json() of a local alias for another Context",
      code: "import type { Context } from './context'; type Ctx = Context<Env>; async function f(c: Ctx) { const body = await c.req.json(); return body.name; }",
    },
    {
      name: "req.json() of an untyped parameter",
      code: "async function f(c) { const body = await c.req.json(); return body.name; }",
    },
    {
      name: "json() of another property of a Hono context",
      code: "import { Hono } from 'hono'; const app = new Hono(); app.post('/a', async (c) => { const body = await c.var.json(); return c.json(body.name); });",
    },
    {
      name: "returns a response body as unknown for another boundary to decode",
      code: "async function load(response: Response) { return response.json<unknown>(); }",
    },
    {
      name: "decodes a polymorphic response before returning it",
      code: "import { z } from 'zod'; const Result = z.discriminatedUnion('kind', [z.object({ kind: z.literal('one'), id: z.string() }), z.object({ kind: z.literal('many'), ids: z.array(z.string()) })]); async function load(response: Response) { return Result.parse(await response.json()); }",
    },
    {
      name: "returns already decoded data from an opaque client",
      code: "import { client } from './decoded-client'; async function load() { return client.json<Item>(); }",
    },
    {
      name: "passes a type argument to an opaque wrapper with the same method name",
      code: "import { request } from './client'; async function load() { const response = await request(); return response.json<Item>(); }",
    },
    {
      name: "does not infer fetch provenance from a local wrapper's annotations",
      code: "import { request } from './client'; async function wrapper(): Promise<Response> { const response: Response = await request(); return response; } async function load() { const response = await wrapper(); return response.json<Item>(); }",
    },
    {
      name: "allows round-tripping a typed value through a locally constructed response",
      code: "function load(item: Item) { const response: Response = new Response(JSON.stringify(item)); return response.json<Item>(); }",
    },
    {
      name: "abstains when a local wrapper can return a different response",
      code: "async function request(local: boolean) { if (local) return decodedResponse(); const response = await fetch('/items'); return response; } async function load(local: boolean) { const response = await request(local); return response.json<Item>(); }",
    },
    {
      name: "does not confuse a shadowed Response annotation with a platform type",
      code: "type Response = { json<T>(): Promise<T> }; async function load(response: Response) { return response.json<Item>(); }",
    },
    {
      name: "validates payloads fetched through a destructured native alias",
      code: "const {fetch: transport} = globalThis; async function load() { const response = await transport('/items'); const body = ItemSchema.parse(await response.json()); return body.id; }",
    },
    {
      name: "does not infer native fetch from a shadowed receiver",
      code: "async function load(globalThis) { const {fetch: transport} = globalThis; const response = await transport('/items'); const body = await response.json(); return body.id; }",
    },
    {
      name: "does not infer native fetch from a dynamic computed member",
      code: "async function load(method) { const response = await globalThis[method]('/items'); const body = await response.json(); return body.id; }",
    },

    { name: "native JSON round trip is not an external payload source", code: "function normalize(schema) { const normalized = JSON.parse(JSON.stringify(schema)); return normalized.properties; }" },
    { name: "shadowed Response annotation is not a native response", code: "type Response = { json(): { id: string } }; function render(model: Response) { const value = model.json(); return value.id; }" },
    { name: "reassigned response is not proven native", code: "async function render() { let response = await fetch('/items'); response = model; const value = response.json(); return value.id; }" },
    { name: "untyped response name alone does not establish provenance", code: "async function render(response) { const value = await response.json(); return value.id; }" },
    { name: "arbitrary model json is not a network response", code: "function render(model) { const value = model.json(); return value.id; }" },
    { name: "shadowed JSON parser is not native JSON", code: "function render(JSON) { const value = JSON.parse(raw); return value.id; }" },
    { name: "public no-match example", filename: "src/client.ts", code: "import { z } from 'zod';\nconst UserSchema = z.object({ id: z.string() });\nasync function load(response: Response) { const body = UserSchema.parse(await response.json()); return body.id; }" },
    {
      name: "allows integration scripts to inspect the real transport payload",
      filename: "/repo/scripts/e2e-scenario.mjs",
      code: "const payload = await response.json(); console.log(payload.id);",
    },

    {
      code: "async function t(page) { const loaderData = JSON.parse(await page.innerHTML()); expect(loaderData.method).toEqual('GET'); }",
    },

    {
      code: "const packageJson = JSON.parse(readFileSync(p, 'utf8')); const v = packageJson.version;",
    },
    {
      code: "async function f(metaPath) { const meta = JSON.parse(await fs.readFile(metaPath, 'utf-8')); return meta.pages; }",
    },
    {
      code: "const manifest = JSON.parse(readJsonSync(path)); return manifest.version;",
    },
    {
      name: "allows a local file read stored before JSON parsing",
      code: "const text = readFileSync(path, 'utf8'); const manifest = JSON.parse(text); return manifest.version;",
    },
    {
      name: "allows an awaited local file read stored before JSON parsing",
      code: "async function f(path) { const text = await fs.readFile(path, 'utf8'); const manifest = JSON.parse(text); return manifest.version; }",
    },
    {
      name: "allows a same-scope alias of local file text",
      code: "const text = readFileSync(path, 'utf8'); const alias = text; const manifest = JSON.parse(alias); return manifest.version;",
    },

    {
      code: "async function t(res: Response) { const body = await res.json(); use(body.id); }",
      filename: "/repo/src/__tests__/api.test.ts",
    },

    {
      code: "async function f(r: Response) { const body = await r.json(); return body.id; }",
      filename: "/repo/src/openapi-gen/client.ts",
    },

    { code: "const x = { foo: 1 }; doStuff(x.foo);" },

    {
      code: "async function f(r: Response) { const data = ZUser.parse(await r.json()); return data.name; }",
    },

    {
      code: "async function f(r: Response) { const data = ZUser.safeParse(await r.json()); }",
    },

    {
      code: "async function f(r: Response) { const data = await r.json(); return data; }",
    },

    {
      code: "async function f(r: Response) { return ZUser.parse(await r.json()); }",
    },

    {
      code: "async function f(r: Response) { return (await r.json()).safeParse(); }",
    },

    {
      code: "async function f(r: Response) { let data = await r.json(); data = ZUser.parse(data); return data.name; }",
    },

    {
      code: "async function f(r: Response) { const body = await r.json(); if (isProtectedResourceMetadata(body)) { return body.resource; } }",
    },

    {
      code: "async function f(r: Response) { const body = await r.json(); if (!isValidPayload(body)) throw new Error('x'); return body.id; }",
    },

    {
      code: "async function f(r: Response) { const body = await r.json(); if (validate(body)) { return body.value; } }",
    },

    {
      code: "async function f(r: Response) { const body = await r.json(); return accepts(body) ? body.value : null; }",
    },
    {
      code: "async function f(r: Response) { const body = await r.json(); while (accepts(body) && ready) { return body.value; } }",
    },

    {
      code: "async function f(req: Request) { const { cacheTag } = await req.json(); if (typeof cacheTag !== 'string') { return new Response(null, { status: 400 }); } return cacheTag; }",
    },

    {
      code: "async function f(r: Response) { const body = await r.json(); if (typeof body.id !== 'string') { throw new Error('bad'); } }",
    },
    {
      code: "async function f(r: Response) { const body = await r.json(); if (!Array.isArray(body.items)) { throw new Error('bad'); } }",
    },
    {
      code: "async function f(r: Response) { const body = await r.json(); if (typeof (body.id as unknown) !== 'string') { throw new Error('bad'); } }",
    },
    {
      code: "async function f(r: Response) { const responseJson = await r.json(); return validateLicenseDetails(responseJson.data); }",
    },
    {
      code: "async function f(r: Response) { const body = await r.json(); return decodeToken(body.token); }",
    },
    {
      code: "async function f(r: Response) { const body = await r.json(); assertIdentifier(body.id); return coerceCount(body.count); }",
    },

    {
      code: "async function f(r: Response) { const e = await r.json().catch(() => ({})); return e; }",
    },

    {
      code: "async function f(r: Response) { const d = await r.json().then(ZUser.parse); return d.name; }",
    },
    {
      code: "async function f(r: Response) { const d = await r.json().then(ZUser.safeParse); return d.success; }",
    },
    {
      name: "validation of fulfillment survives later cleanup",
      code: "async function f(r: Response) { const d = await r.json().then(ZUser.parse).finally(cleanup); return d.name; }",
    },
    {
      name: "computed fulfillment parser remains a validation boundary",
      code: "async function f(r: Response) { const d = await r.json()['then'](ZUser['safeParse']); return d.success; }",
    },
    {
      name: "shadowed JSON can be a source-owned schema parser",
      code: "async function f(r: Response, JSON) { const d = await r.json().then(JSON.parse); return d.name; }",
    },
    {
      name: "a global JSON parse wrapper can validate fulfillment",
      filename: "src/client.ts",
      code: "import { z } from 'zod'; const UserSchema = z.object({ id: z.string() }); const nativeParse = JSON.parse; JSON.parse = text => UserSchema.parse(nativeParse(text)); async function f(r: Response) { const d = await r.json().then(JSON.parse); return d.id; }",
    },
    {
      name: "a leading spread can place the parser in the fulfillment position",
      code: "async function f(r: Response) { const d = await r.json().then(...([] as const), ZUser.parse); return d.name; }",
    },
    {
      name: "a fulfillment arrow can validate before the rejection parser",
      filename: "src/client.ts",
      code: "import { z } from 'zod'; const UserSchema = z.object({ id: z.string() }); async function f(r: Response) { const d = await r.json().then(value => UserSchema.parse(value), UserSchema.parse); return d.id; }",
    },
    {
      name: "an opaque fulfillment transform can replace the raw payload",
      code: "async function f(r: Response) { const d = await r.json().then(() => ({ id: 'local' }), ZUser.parse); return d.id; }",
    },
    {
      name: "a shadowed undefined can be a fulfillment parser",
      code: "async function f(r: Response, undefined: typeof ZUser.parse) { const d = await r.json().then(undefined, ZUser.parse); return d.name; }",
    },
    {
      name: "an identity-shaped callback can validate before returning its input",
      filename: "src/client.ts",
      code: "import { z } from 'zod'; const UserSchema = z.object({ id: z.string() }); async function f(r: Response) { const d = await r.json().then(value => { UserSchema.parse(value); return value; }, UserSchema.parse); return d.id; }",
    },

    { code: "const raw = JSON.parse(text); const data = Schema.parse(raw); use(data.foo);" },
    { code: "const data = Schema.parse(JSON.parse(text)); use(data.foo);" },
    { code: "const r = Schema.safeParse(JSON.parse(text));" },

    { code: "const raw = JSON.parse(text); send(raw);" },
    {
      name: "allows a simple alias that remains opaque",
      code: "async function f(r: Response) { const raw = await r.json(); const alias = raw; return alias; }",
    },
    {
      name: "allows an alias reassigned to a parsed value",
      code: "async function f(r: Response) { const raw = await r.json(); let alias = raw; alias = Schema.parse(alias); return alias.id; }",
    },
    {
      name: "validation through the source clears its local aliases",
      code: "async function f(r: Response) { const raw = await r.json(); const alias = raw; if (isPayload(raw)) return alias.id; }",
    },
    {
      name: "validation through an alias clears the shared source payload",
      code: "async function f(r: Response) { const raw = await r.json(); const alias = raw; if (isPayload(alias)) return raw.id; }",
    },
    {
      name: "does not taint an alias of an ordinary local value",
      code: "const raw = { id: 'local' }; const alias = raw; return alias.id;",
    },

    { code: "const data = YAML.parse(text); use(data.foo);" },
    { code: "const data = Schema.parse(text); use(data.foo);" },

    { code: "const d = JSON.parse(text); if (isConfig(d)) { use(d.foo); }" },
    {
      name: "allows an extracted primitive used only in its validated conditional branch",
      code: "const payload = JSON.parse(text); const exp = payload.exp; return typeof exp === 'number' ? exp : null;",
    },
    {
      name: "allows an extracted array used only in its validated conditional branch",
      code: "const payload = JSON.parse(text); const items = payload.items; return Array.isArray(items) ? items : [];",
    },
    {
      name: "allows a parsed root used inside its proven array branch",
      code: "const parsed = JSON.parse(text); if (Array.isArray(parsed)) return parsed.map(String); return [];",
    },
    {
      name: "allows a field used inside its proven primitive branch",
      code: "async function f(r: Response) { const body = await r.json(); return typeof body.id === 'string' ? body.id.trim() : null; }",
    },
    { name: "documented example unvalidated-payload-dynamic-member", filename: "src/client.ts", code: "async function load(response: Response) { const body = await response[auditDynamicMember](); return body[auditDynamicMember]; }" },
    { name: "allows an untyped JSON return", code: "async function load(response: Response): Promise<unknown> { return response.json(); }" },
    { name: "allows a JSON result asserted unknown", code: "async function load(path: string) { const response = await fetch(path); return (await response.json()) as unknown; }" },
    {
      name: "allows casting a local file read JSON.parse result",
      code: "function loadConfig(path: string) { return JSON.parse(readFileSync(path, 'utf8')) as Config; }",
    },
    {
      name: "allows casting an aliased local file read JSON.parse result",
      code: "async function loadConfig(path: string) { const text = await readFile(path, 'utf8'); return JSON.parse(text) as Config; }",
    },
    {
      name: "allows casting a JSON.parse(JSON.stringify(...)) round trip",
      code: "function cloneConfig(value: unknown) { return JSON.parse(JSON.stringify(value)) as Config; }",
    },
    {
      name: "allows non-returned cast shape whose read field is validated via typeof",
      code: "async function load(res: Response) { const body = (await res.json()) as { token?: unknown }; if (typeof body.token !== 'string') throw new Error('bad'); return body.token; }",
    },
    {
      name: "allows returning an aliased payload after a dominating type guard",
      code: "async function load(res: Response) { const body = await res.json(); if (isUser(body)) return body as User; return null; }",
    },
    {
      name: "allows widening JSON.parse output to unknown",
      code: "function decode(raw: string) { return JSON.parse(raw) as unknown; }",
    },
    {
      name: "allows asserting JSON.parse output as const",
      code: "function decode(raw: string) { return JSON.parse(raw) as const; }",
    },
    {
      name: "allows non-Response json() casts on arbitrary models",
      code: "function render(model: CustomModel) { return model.json() as View; }",
    },
    {
      name: "allows ordinary generic identity and nullable returns",
      code: "function identity<T>(x: T): T { return x; } function empty<T>(): T | null { return null; }",
    },
    {
      name: "allows honest Promise<T | null> return on empty HTTP responses",
      code: "async function load<T>(res: Response, schema: { parse: (v: unknown) => T }): Promise<T | null> { if (res.status === 204) return null; return schema.parse(await res.json()); }",
    },
    {
      name: "skips cast JSON.parse returns in script files",
      filename: "/repo/scripts/check-config.mts",
      code: "function decode(raw: string) { return JSON.parse(raw) as Config; }",
    },
    {
      name: "skips nullish generic casts in test files",
      filename: "/repo/src/__tests__/client.test.ts",
      code: "async function request<T>(res: Response): Promise<T> { if (res.status === 204) return null as T; return schema.parse(await res.json()); }",
    },
    {
      name: "a then handler parses its payload",
      code: "fetch('/api/market').then((r) => r.json()).then((data: unknown) => { const market = MarketSchema.parse(data); setIndex(market.index); });",
    },
    {
      name: "a then handler checks its payload with a schema result",
      code: "fetch('/api/market').then((r) => r.json()).then((data) => { const parsed = MarketSchema.safeParse(data); if (!parsed.success) return; setIndex(parsed.data.index); });",
    },
    {
      name: "a then handler reads its payload behind a named guard",
      code: "fetch('/api/market').then((r) => r.json()).then((data) => { if (!isMarket(data)) return; setIndex(data.index); });",
    },
    {
      name: "a then handler replaces its payload with the parsed value",
      code: "fetch('/api/market').then((r) => r.json()).then((data) => { data = MarketSchema.parse(data); setIndex(data.index); });",
    },
    {
      name: "a then handler reads a field in the branch that checked it",
      code: "fetch('/api/market').then((r) => r.json()).then((d: { last?: number }) => { if (typeof d.last === 'number') seek(d.last); });",
    },
    {
      name: "a field check covers the operands after it and the branch",
      code: "fetch('/api/market').then((r) => r.json()).then((d: { last?: number }) => { if (!stopped && typeof d.last === 'number' && d.last > 0) seek(d.last); });",
    },
    {
      name: "a check joined with others covers a conditional value",
      code: "fetch('/api/market').then((r) => r.json()).then((d) => seek(ready && typeof d.last === 'number' ? d.last : 0));",
    },
    {
      name: "a check of the whole payload covers the operands after it",
      code: "fetch('/api/market').then((r) => r.json()).then((rows) => { if (Array.isArray(rows) && rows.length > 0) setSize(1); });",
    },
    {
      name: "a check of a destructured field covers the operands after it",
      code: "fetch('/api/market').then((r) => r.json()).then(({ last }) => { if (typeof last === 'number' && last > 0) seek(last); });",
    },
    {
      name: "a then handler destructures a field and checks it in a branch",
      code: "fetch('/api/market').then((r) => r.json()).then(({ last }) => { if (typeof last === 'number') seek(last); });",
    },
    {
      name: "a then handler destructures a field and rejects other types first",
      code: "fetch('/api/market').then((r) => r.json()).then(({ last }) => { if (typeof last !== 'number') return; seek(last); });",
    },
    {
      name: "other handler parameters don't widen the destructured payload",
      code: "fetch('/api/market').then((r) => r.json()).then(function handle({ last }, other) { if (typeof last === 'number') seek(last, other); });",
    },
    {
      name: "a then handler hands its payload on whole",
      code: "fetch('/api/market').then((r) => r.json()).then((data: Row[]) => { setRows(data); });",
    },
    {
      name: "a then handler passed by name is out of scope",
      code: "fetch('/api/market').then((r) => r.json()).then(setRows);",
    },
    {
      name: "a then handler returns its payload whole",
      code: "const load = () => fetch('/api/market').then((r) => r.json()).then((data) => data as Market);",
    },
    {
      name: "an opaque step separates the payload from the handler",
      code: "fetch('/api/market').then((r) => r.json()).then(toMarket).then((data) => setIndex(data.index));",
    },
    {
      name: "an inline transform separates the payload from the handler",
      code: "fetch('/api/market').then((r) => r.json()).then((data) => MarketSchema.parse(data)).then((data) => setIndex(data.index));",
    },
    {
      name: "a JSON callback that parses its body holds no raw payload",
      code: "fetch('/api/market').then(async (r) => MarketSchema.parse(await r.json())).then((data) => setIndex(data.index));",
    },
    {
      name: "a JSON callback that parses on one path is not followed",
      code: "fetch('/api/market').then((r) => { if (r.ok) return r.json(); return loadCached(); }).then((data) => setIndex(data.index));",
    },
    {
      name: "a JSON callback with a parsed conditional branch is not followed",
      code: "fetch('/api/market').then((r) => r.ok ? r.json() : loadCached()).then((data) => setIndex(data.index));",
    },
    {
      name: "a text body is not a JSON payload",
      code: "fetch('/notes').then((r) => r.text()).then((text) => setSize(text.length));",
    },
    {
      name: "a JSON call with an argument is another method",
      code: "fetch('/notes').then((r) => r.json(Market)).then((data) => setIndex(data.index));",
    },
    {
      name: "a callback without a body holds no JSON payload",
      code: "fetch('/ping').then((r) => null).then((data) => setIndex(data.index));",
    },
    {
      name: "the JSON of another object is not the response body",
      code: "fetch('/ping').then((r) => store.json()).then((data) => setIndex(data.index));",
    },
    {
      name: "a shadowed response name is another object",
      code: "fetch('/ping').then((r) => { { const r = openStore(); return r.json(); } }).then((data) => setIndex(data.index));",
    },
    {
      name: "a replaced response is not the fetched one",
      code: "fetch('/ping').then((r) => { r = openStore(); return r.json(); }).then((data) => setIndex(data.index));",
    },
    {
      name: "a generator callback returns an iterator",
      code: "fetch('/ping').then(function* (r) { return r.json(); }).then((data) => setIndex(data.index));",
    },
    {
      name: "a destructured response in the JSON callback is not followed",
      code: "fetch('/ping').then(({ json }) => json()).then((data) => setIndex(data.index));",
    },
    {
      name: "a rejection handler gets the error",
      code: "fetch('/api/market').then((r) => r.json()).then(undefined, (error) => setError(error.message));",
    },
    {
      name: "a catch handler gets the error",
      code: "fetch('/api/market').then((r) => r.json()).catch((error) => setError(error.message));",
    },
    {
      name: "the response handler itself reads the response",
      code: "fetch('/ping').then((r) => setStatus(r.status));",
    },
    {
      name: "an annotated response from another promise stays silent in the handler",
      code: "loadMarket().then((r: Response) => r.json()).then((data) => setIndex(data.index));",
    },
    {
      name: "a handler inside the callback of another promise stays silent",
      code: "loadMarket().then((r) => r.json().then((data) => setIndex(data.index)));",
    },
    {
      name: "a then on another promise stays silent",
      code: "loadMarket().then((r) => r.json()).then((data) => setIndex(data.index));",
    },
    {
      name: "a local fetch is not the native one",
      code: "import { fetch } from './client'; fetch('/api/market').then((r) => r.json()).then((data) => setIndex(data.index));",
    },
    {
      name: "a handler without parameters reads nothing",
      code: "fetch('/api/market').then((r) => r.json()).then(() => setIndex(market.index));",
    },
    {
      name: "a check covers the operands after it on an awaited payload",
      code: "async function f(r: Response) { const d = await r.json(); if (ready && typeof d.last === 'number' && d.last > 0) seek(d.last); }",
    },
    {
      name: "a check covers the operands after it on a field destructured from an awaited payload",
      code: "async function f(r: Response) { const { last } = await r.json(); if (typeof last === 'number' && last > 0) seek(last); }",
    },
    {
      name: "a check covers the expression it guards",
      code: "async function f(r: Response) { const d = await r.json(); return typeof d.last === 'number' && d.last > 0; }",
    },
    {
      name: "a negated joined check rejects other types first",
      code: "async function f(r: Response) { const d = await r.json(); if (!(ready && typeof d.last === 'number')) return; seek(d.last); }",
    },
    {
      name: "an awaited fetch callback result goes to a schema",
      code: "async function f() { const market = MarketSchema.parse(await fetch('/api/market').then((r) => r.json())); setIndex(market.index); }",
    },
    {
      name: "a payload promise in a variable goes to a schema",
      code: "const body = fetch('/api/market').then((r) => r.json()); body.then((raw: unknown) => { setIndex(MarketSchema.parse(raw).index); });",
    },
    {
      name: "a payload promise in a variable goes to a parser by name",
      code: "const body = fetch('/api/market').then((r) => r.json()); body.then(MarketSchema.parse).then((market) => setIndex(market.index));",
    },
    {
      name: "the JSON callback of a payload promise in a variable parses it",
      code: "async function f() { const market = await fetch('/api/market').then(async (r) => MarketSchema.parse(await r.json())); setIndex(market.index); }",
    },
    {
      name: "a payload parsed inside the fetch callback",
      code: "fetch('/api/market').then((r) => r.json().then((raw: unknown) => setIndex(MarketSchema.parse(raw).index)));",
    },
    {
      name: "an awaited fetch callback result returned whole",
      code: "async function f() { const market = await fetch('/api/market').then((r) => r.json()); return market as Market; }",
    },
    {
      name: "a reject method of another object is an opaque result",
      code: "fetch('/api/market').then((r) => r.ok ? r.json() : store.reject()).then((data) => setIndex(data.index));",
    },
    {
      name: "a shadowed Promise is an opaque result",
      code: "function f(Promise) { fetch('/api/market').then((r) => r.ok ? r.json() : Promise.reject()).then((data) => setIndex(data.index)); }",
    },
    {
      name: "another Promise method is an opaque result",
      code: "fetch('/api/market').then((r) => r.ok ? r.json() : Promise.resolve(cached)).then((data) => setIndex(data.index));",
    },
    {
      name: "a filled literal is an opaque result",
      code: "fetch('/api/market').then((r) => r.ok ? r.json() : { index: 1 }).then((data) => setIndex(data.index));",
    },
    {
      name: "a filled list is an opaque result",
      code: "fetch('/api/market').then((r) => r.ok ? r.json() : [1]).then((data) => setIndex(data.length));",
    },
    {
      name: "only empty results hold no payload",
      code: "fetch('/api/market').then((r) => r.ok ? {} : []).then((data) => setIndex(data.index));",
    },
    {
      name: "the second callback parameter is not the response",
      code: "fetch('/api/market').then((first, r) => r.json()).then((data) => setIndex(data.index));",
    },
    {
      name: "a rejection callback does not receive the response",
      code: "fetch('/api/market').then(null, (r) => r.json().then((data) => setIndex(data.index)));",
    },
    {
      name: "a callback of another promise method does not receive the response",
      code: "fetch('/api/market').catch((r) => r.json().then((data) => setIndex(data.index)));",
    },
    {
      name: "a joined rejecting check covers its later operands and what follows",
      code: "async function f(r: Response) { const d = await r.json(); if (typeof d.last !== 'number' || d.last < 0) return; seek(d.last); }",
    },
    {
      name: "a rejecting check after another operand covers what follows",
      code: "async function f(r: Response) { const d = await r.json(); if (!ready || typeof d.last !== 'number') throw new Error('bad'); seek(d.last); }",
    },
    {
      name: "a joined rejecting check in a then handler",
      code: "fetch('/api/market').then((r) => r.json()).then((d) => { if (!d || typeof d.last !== 'number' || d.last < 0) return; seek(d.last); });",
    },
    {
      name: "a joined rejecting check of a destructured field",
      code: "fetch('/api/market').then((r) => r.json()).then(({ last }) => { if (typeof last !== 'number' || last < 0) return; seek(last); });",
    },
    {
      name: "a joined rejecting check covers the other branch",
      code: "async function f(r: Response) { const d = await r.json(); if (typeof d.last !== 'number' || paused) stop(); else seek(d.last); }",
    },
    {
      name: "a guard call covers the operands after it",
      code: "async function f(r: Response) { const d = await r.json(); return isMarket(d) && d.index > 0; }",
    },
    {
      name: "a guard call joined with another check covers the branch in a handler",
      code: "fetch('/api/market').then((r) => r.json()).then((d: unknown) => { if (isMarket(d) && d.index > 0) { seek(d.index); } });",
    },
    {
      name: "a rejecting guard call joined with a null test",
      code: "async function f(r: Response) { const d = await r.json(); if (!d || !isMarket(d)) return; seek(d.index); }",
    },
    {
      name: "a rejecting guard call joined with a null test in a handler",
      code: "fetch('/api/market').then((r) => r.json()).then((d: unknown) => { if (!d || !isMarket(d)) return; seek(d.index); });",
    },
    {
      name: "a guard call proves the elements of a list",
      code: "async function f(r: Response) { const d = await r.json(); return isMarketList(d) && d[0].index > 0; }",
    },
    {
      name: "a list check covers the list methods after it",
      code: "async function f(r: Response) { const d = await r.json(); return Array.isArray(d) && d.map(toRow); }",
    },
    {
      name: "an optional chain in the check covers the plain read",
      code: "fetch('/api/market').then((r) => r.json()).then((d) => { if (typeof d?.last === 'number' && d.last > 0) seek(d.last); });",
    },
    {
      name: "a field kept in a constant is checked with other operands",
      code: "async function f(r: Response) { const d = await r.json(); const last = d.last; if (typeof last === 'number' && last > 0) seek(last); }",
    },
    {
      name: "a new check after a write covers the read after it",
      code: "async function f(r: Response) { const d = await r.json(); if (ready && typeof d.last === 'number') d.last = 0; if (ready && typeof d.last === 'number') seek(d.last); }",
    },
    {
      name: "a write after the read does not end the check",
      code: "async function f(r: Response) { const d: unknown = await r.json(); if (ready && typeof d.last === 'number') { seek(d.last); d.last = 0; } }",
    },
    {
      name: "an unawaited body goes to a parser",
      code: "function f(r: Response) { const body = r.json(); return body.then(MarketSchema.parse); }",
    },
    {
      name: "NextResponse.json static factory is not an incoming payload",
      code: "import { NextResponse } from 'next/server'; export function GET() { const res = NextResponse.json({ ok: true }); return res; }",
    },
    {
      name: "NextResponse.json with a type argument is not an incoming payload",
      code: "import { NextResponse } from 'next/server'; interface Reply { ok: boolean } export function GET() { return NextResponse.json<Reply>({ ok: true }); }",
    },
    {
      name: "a NextRequest body validated with a schema",
      code: "import { type NextRequest, NextResponse } from 'next/server'; export async function POST(req: NextRequest) { const body = Schema.parse(await req.json()); return NextResponse.json({ name: body.name }); }",
    },
    {
      name: "a NextRequest body checked by hand",
      code: "import type { NextRequest } from 'next/server'; export async function POST(req: NextRequest) { const body = await req.json(); if (typeof body.name !== 'string') return null; return body.name; }",
    },
    {
      name: "a NextRequest body returned whole matches Request behavior",
      code: "import type { NextRequest } from 'next/server'; export async function POST(req: NextRequest) { return req.json<Item>(); }",
    },
    {
      name: "a shadowed local NextRequest type is not next/server NextRequest",
      code: "type NextRequest = { json(): Promise<{ name: string }> }; export async function POST(req: NextRequest) { const body = await req.json(); return body.name; }",
    },
    {
      name: "a NextRequest imported from another module is not next/server NextRequest",
      code: "import type { NextRequest } from './next-server'; export async function POST(req: NextRequest) { const body = await req.json(); return body.name; }",
    },
    {
      name: "new NextRequest from a type-only import is not a runtime next/server constructor",
      code: "import type { NextRequest } from 'next/server'; async function f() { const req = new NextRequest('https://example.com'); const body = await req.json(); return body.id; }",
    },
    {
      name: "new NextRequest from an inline type import is not a runtime next/server constructor",
      code: "import { type NextRequest } from 'next/server'; async function f() { const req = new NextRequest('https://example.com'); const body = await req.json(); return body.id; }",
    },
    {
      name: "new namespace NextRequest from a type-only namespace import is not a runtime constructor",
      code: "import type * as nextServer from 'next/server'; async function f() { const req = new nextServer.NextRequest('https://example.com'); const body = await req.json(); return body.id; }",
    },
    {
      name: "a shadowed Readonly wrapper does not prove NextRequest",
      code: "import type { NextRequest } from 'next/server'; type Readonly<T> = { json(): Promise<{ id: string }> }; async function POST(req: Readonly<NextRequest>) { const body = await req.json(); return body.id; }",
    },
    {
      name: "a generic alias of NextRequest is not followed",
      code: "import type { NextRequest } from 'next/server'; type AppRequest<T> = NextRequest; async function POST(req: AppRequest<string>) { const body = await req.json(); return body.id; }",
    },
    {
      name: "a cyclic local type alias terminates cleanly",
      code: "type A = B; type B = A; async function POST(req: A) { const body = await req.json(); return body.id; }",
    },
    {
      name: "clone with arguments or on an opaque object is not a proven response",
      code: "async function f(req: Request, model: CustomModel) { const a = await req.clone(opts).json(); const b = await model.clone().json(); return [a.id, b.id]; }",
    },
    {
      name: "a let response reassigned from an opaque source stays silent",
      code: "async function f() { let res: Response; res = await getOpaque(); const body = await res.json(); return body.id; }",
    },
    {
      name: "a conditional or nullish fallback with a non-empty alternative stays silent",
      code: "async function f(r: Response) { const a = r.ok ? await r.json() : cached; const b = (await r.json()) ?? fallback; return [a.id, b.id]; }",
    },
    {
      name: "a ternary narrowing an existing payload stays safe",
      code: "async function f(r: Response) { const raw = await r.json(); const items = Array.isArray(raw) ? raw : []; const user = isUser(raw) ? raw : null; return [items.length, user?.name]; }",
    },
    {
      name: "Array.isArray allows array properties and methods in an if branch",
      code: "async function f(r: Response) { const d = await r.json(); if (Array.isArray(d)) return d.length + d.map(String).length; if (Array.isArray(d.rows)) return d.rows.length; return 0; }",
    },
    {
      name: "a shadowed Boolean helper can act as a local guard",
      code: "async function f(r: Response) { const Boolean = (v: unknown): v is { id: string } => typeof v === 'object' && v !== null; const body = await r.json(); if (Boolean(body)) return body.id; return null; }",
    },
    {
      name: "a write after the read in a plain validated branch does not invalidate it",
      code: "async function f(r: Response) { const d = await r.json(); if (typeof d.a === 'string') { seek(d.a); d.a = other(); } }",
    },
    {
      name: "Array.isArray allows bare element access and computed length",
      code: "async function f(r: Response) { const value = await r.json(); const first = Array.isArray(value) ? value[0] : value; const len = Array.isArray(value) ? value['length'] : 0; return [first, len]; }",
    },
    {
      name: "catch-block safe reassignment validates reads inside the same catch clause",
      code: "async function f(req: Request) { let body: unknown; try { body = await req.json(); return Schema.parse(body).id; } catch { body = { id: 'x' }; return (body as { id: string }).id; } }",
    },
    {
      name: "catch-block fallback parse validates reads inside the same catch clause",
      code: "async function f(req: Request) { let body = await req.json(); try { return Strict.parse(body).id; } catch { body = Fallback.parse(body); return (body as { id: string }).id; } }",
    },
    {
      name: "alias created after a dominating guard inherits guard dominance",
      code: "async function f(r: Response) { const raw = await r.json(); if (!isUser(raw)) return null; const user = raw; return user.id; }",
    },
    {
      name: "nullish-coalesced alias created after a dominating guard inherits guard dominance",
      code: "async function f(r: Response) { const raw = await r.json(); if (!isUser(raw)) return null; const user = raw ?? {}; return user.id; }",
    },
    {
      name: "NextRequest union with a non-Request custom type stays silent",
      code: "import type { NextRequest } from 'next/server'; type Custom = { json(): Promise<{ id: string }> }; export async function POST(req: NextRequest | Custom) { const body = await req.json(); return body.id; }",
    },
    {
      name: "NextRequest union with a shadowed Request type stays silent",
      code: "import type { NextRequest } from 'next/server'; type Request = { json(): Promise<{ id: string }> }; export async function POST(req: NextRequest | Request) { const body = await req.json(); return body.id; }",
    },
    {
      name: "let response assigned only nullish literals is not a proven response",
      code: "async function f() { let res: Response | null = null; res = undefined; const body = await res!.json(); return body.id; }",
    },
    {
      name: "self-assignment of a validated member in an if branch stays valid",
      code: "async function f(r: Response) { const body = await r.json(); if (typeof body.name === 'string') { body.name = body.name.trim(); } }",
    },
    {
      name: "self-assignment of a validated member after a rejecting guard stays valid",
      code: "async function f(r: Response) { const body = await r.json(); if (typeof body.name !== 'string') return null; body.name = body.name.trim(); }",
    },
    {
      name: "self-assignment of an array element after Array.isArray stays valid",
      code: "async function f(r: Response) { const d = await r.json(); if (Array.isArray(d)) { d[0] = String(d[0]); } }",
    },
    {
      name: "array element mutation does not invalidate Array.isArray for array properties or methods",
      code: "async function f(r: Response) { const d = await r.json(); if (Array.isArray(d)) { d[0] = 'fixed'; return d.length; } return 0; }",
    },
    {
      name: "array normalization loop after Array.isArray stays valid",
      code: "async function f(r: Response) { const d = await r.json(); if (Array.isArray(d)) { for (let i = 0; i < d.length; i++) { d[i] = String(d[i]); } return d.map((x) => x); } return []; }",
    },
    {
      name: "writing an unrelated sibling field does not invalidate a checked field",
      code: "async function f(r: Response) { const body = await r.json(); if (typeof body.name === 'string' && typeof body.other === 'number') { body.other = 1; return body.name.trim(); } return null; }",
    },
    {
      name: "catch fallback clears taint when the try block unconditionally terminates",
      code: "async function f(req: Request) { let data: { id: string } = { id: 'init' }; try { data = await req.json(); if (isUser(data)) return data.id; return 'invalid'; } catch { data = { id: 'fallback' }; } return data.id; }",
    },
  ],
  invalid: [
    {
      name: "reports an asserted JSON return from a native fetch",
      code: "async function request<T>(path: string): Promise<T> { const response = await fetch(path); return (await response.json()) as T; }",
      errors: [{ messageId: "assertedResponseCast" }],
    },
    {
      name: "reports a bare JSON return typed by the function's type parameter",
      code: "async function request<T>(response: Response): Promise<T> { return response.json(); }",
      errors: [{ messageId: "assertedResponseCast" }],
    },
    {
      name: "reports a generic JSON return from a local native-fetch wrapper",
      code: "async function request(path: string): Promise<Response> { const response = await fetch(path); if (!response.ok) throw new Error('Request failed'); return response; } async function load() { const response = await request('/items'); return response.json<Item>(); }",
      errors: [{ messageId: "assertedResponseReturn" }],
    },
    {
      name: "reports a directly awaited JSON return from a native response",
      code: "async function load(response: Response) { return await response.json<Item>(); }",
      errors: [{ messageId: "assertedResponseReturn" }],
    },
    {
      name: "reports a typed JSON result from a concise arrow",
      code: "const load = (response: Response) => response.json<Item>();",
      errors: [{ messageId: "assertedResponseReturn" }],
    },
    {
      name: "rejection parsing does not validate successful response JSON",
      code: "async function f(r: Response) { const d = await r.json().catch(ZUser.parse); return d.name; }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "finally ignores a successful safeParse result",
      code: "async function f(r: Response) { const d = await r.json().finally(ZUser.safeParse); return d.name; }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "a then rejection callback does not parse fulfillment",
      code: "async function f(r: Response) { const d = await r.json().then(undefined, ZUser.parse); return d.name; }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "a parser after the fulfillment callback does not validate its identity result",
      code: "async function f(r: Response) { const d = await r.json().then(value => value, ZUser.parse); return d.name; }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "null fulfillment leaves successful payloads unvalidated",
      code: "async function f(r: Response) { const d = await r.json().then(null, ZUser.parse); return d.name; }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "a lone identity return preserves the raw fulfilled payload",
      code: "async function f(r: Response) { const d = await r.json().then(value => { return value; }, ZUser.parse); return d.name; }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "requires validation after a static computed native fetch",
      code: "async function load() { const response = await globalThis['fetch']('/items'); const body = await response.json(); return body.id; }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "requires validation after a stable native fetch alias",
      code: "const transport = globalThis.fetch; async function load() { const response = await transport('/items'); const body = await response.json(); return body.id; }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "requires validation after a destructured native fetch alias",
      code: "const {fetch: transport} = globalThis; async function load() { const response = await transport('/items'); const body = await response.json(); return body.id; }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },

    { name: "destructured validation in only one branch does not dominate use", code: "async function f(r: Response) { const { id } = await r.json(); if (flag) { if (typeof id !== 'string') throw new Error('bad'); } return id; }", errors: [{ messageId: "unparsedJsonAccess" }] },
    { name: "fetch derived response remains a positive", code: "async function f() { const response = await fetch('/items'); const body = await response.json(); return body.id; }", errors: [{ messageId: "unparsedJsonAccess" }] },
    { name: "Request construction remains a positive", code: "async function f() { const request = new Request('/items'); const body = await request.json(); return body.id; }", errors: [{ messageId: "unparsedJsonAccess" }] },
    { name: "guarded closure does not prove later execution safety", code: "async function f(r: Response) { const body = await r.json(); if (isPayload(body)) return () => body.id; }", errors: [{ messageId: "unparsedJsonAccess" }] },
    { name: "conditional validation does not validate the following path", code: "async function f(r: Response) { const body = await r.json(); if (isPayload(body)) consume(body); return body.id; }", errors: [{ messageId: "unparsedJsonAccess" }] },
    { name: "validation in a deferred function does not dominate outer reads", code: "async function f(r: Response) { const body = await r.json(); const check = () => validatePayload(body); return body.id; }", errors: [{ messageId: "unparsedJsonAccess" }] },
    { name: "an ignored predicate result does not validate a payload", code: "async function f(r: Response) { const body = await r.json(); isPayload(body); return body.id; }", errors: [{ messageId: "unparsedJsonAccess" }] },
    { name: "public match example", filename: "src/client.ts", code: "async function load(response: Response) { const body = await response.json(); return body.id; }", errors: [{ messageId: "unparsedJsonAccess" }] },

    {
      code: "async function f(res: Response) { const body = await res.json(); return body.id; }",
      filename: "/repo/src/clients/user-client.ts",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      code: "async function f(r: Response) { const data = await r.json(); return data.name; }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      code: "async function f(r: Response) { const payload = await r.json(); console.log(payload.id); }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },

    {
      code: "async function f(r: Response) { const { name } = await r.json(); return name; }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },

    {
      code: "async function f(r: Response) { const [first] = await r.json(); return first; }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },

    {
      code: "async function f(r: Response) { const data = await r.json(); const [first] = data; return first; }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },

    {
      code: "async function f(r: Response) { return (await r.json()).name; }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },

    {
      code: "async function f(r: Response) { const d = await r.json(); console.log(d.a); console.log(d.b); }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },

    {
      code: "const data = JSON.parse(text); use(data.foo);",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },

    {
      code: "const name = JSON.parse(text).name;",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },

    {
      code: "const { foo } = JSON.parse(text);",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },

    {
      code: "let foo; ({ foo } = JSON.parse(text));",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      code: "async function f(r: Response) { const body = await r.json(); let id; ({ id } = body); return id; }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },

    {
      code: "async function f(a: Response, b: Response) { let body = await a.json(); body = await b.json(); return body.id; }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "tracks a simple local alias of an unvalidated payload",
      code: "async function f(r: Response) { const raw = await r.json(); const alias = raw; return alias.id; }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "tracks a multi-hop local alias chain",
      code: "async function f(r: Response) { const raw = await r.json(); const first = raw; const second = first; return second.id; }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "tracks an alias introduced by assignment",
      code: "async function f(r: Response) { const raw = await r.json(); let alias = {}; alias = raw; return alias.id; }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "keeps an alias tainted when the source binding is parsed later",
      code: "async function f(r: Response) { let raw = await r.json(); const alias = raw; raw = Schema.parse(raw); return alias.id; }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "keeps the source tainted when only the alias binding is replaced",
      code: "async function f(r: Response) { const raw = await r.json(); let alias = raw; alias = Schema.parse(alias); return raw.id; }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "reassignment detaches local-file provenance",
      code: "let text = readFileSync(path, 'utf8'); text = externalText; const data = JSON.parse(text); return data.id;",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "an extracted property escaping before validation remains unsafe",
      code: "const payload = JSON.parse(text); const exp = payload.exp; consume(exp);",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "a mutable extracted property remains unsafe",
      code: "const payload = JSON.parse(text); let exp = payload.exp; return typeof exp === 'number' ? exp : null;",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "mixed guarded and unguarded uses remain unsafe",
      code: "const payload = JSON.parse(text); const exp = payload.exp; log(exp); return typeof exp === 'number' ? exp : null;",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "an array guard does not validate a parsed root after the guarded branch",
      code: "const parsed = JSON.parse(text); if (Array.isArray(parsed)) consume(parsed); return parsed.id;",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "a field guard does not validate that field after the guarded branch",
      code: `async function f(r: Response) {
        const body = await r.json();
        if (typeof body.id === "string") {
          consume(body.id);
        }
        return body.id;
      }`,
      errors: [{ messageId: "unparsedJsonAccess", line: 6 }],
    },
    {
      name: "validating one extracted field does not clear a sibling field",
      code: "const payload = JSON.parse(text); const exp = payload.exp; const safe = typeof exp === 'number' ? exp : null; return payload.email;",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "a nested-scope extraction does not inherit same-scope validation",
      code: "const payload = JSON.parse(text); function nested() { const exp = payload.exp; return typeof exp === 'number' ? exp : null; } return nested();",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "reports once for multiple bindings of the same payload",
      code: "async function f(r: Response) { const raw = await r.json(); const alias = raw; consume(alias.id); return raw.email; }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },

    {
      code: "async function f(r: Response) { const body = await r.json(); if (typeof body.id !== 'string') { throw new Error('bad'); } return body.email; }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },

    {
      code: "async function f(r: Response) { const { id, email } = await r.json(); if (typeof id !== 'string') { throw new Error('bad'); } return email; }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },

    {
      code: "async function f(r: Response) { const body = await r.json(); return validated(body.data); }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      code: "async function f(r: Response) { const body = await r.json(); return parser(body.data); }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },

    {
      code: "async function f(r: Response) { const body = await r.json(); expect(body.id).toBe('x'); return body.email; }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },

    {
      code: "async function f(r: Response) { const error = await r.json().catch(() => ({})); throw new Error(error.error); }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      code: "async function f(r: Response) { const data = await r.json().catch(() => ({})); throw new Error(data.error || data.message); }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      code: "async function f(r: Response) { const d = await r.json().then((x) => x); return d.name; }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      code: "async function f(r: Response) { const d = await r.json().finally(cleanup); return d.name; }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },

    {
      code: "async function f(res: Response) { if (!res.ok) { const error = await res.json(); toast(error.message); } }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    { name: "documented example unvalidated-payload-static-member", filename: "src/client.ts", code: "async function load(response: Response) { const body = await response[\"json\"](); return body[\"id\"]; }", errors: [{ messageId: "unparsedJsonAccess" }] },
    {
      name: "reports a local alias cast of response.json()",
      code: "async function load(res: Response) { const body = await res.json(); return body as { id: string }; }",
      errors: [{ messageId: "assertedResponseCast" }],
    },
    {
      name: "reports a cast-at-init response.json() variable that is returned",
      code: "async function load(res: Response) { const body = (await res.json()) as { id: string }; return body; }",
      errors: [{ messageId: "assertedResponseCast" }],
    },
    {
      name: "reports a generic Promise<T> helper returning a local alias of response.json()",
      code: "async function request<T>(res: Response): Promise<T> { const body = await res.json(); return body; }",
      errors: [{ messageId: "assertedResponseCast" }],
    },
    {
      name: "reports a direct returned cast through a response.json() catch chain",
      code: "async function load(res: Response) { return (await res.json().catch(() => null)) as { id: string }; }",
      errors: [{ messageId: "assertedResponseCast" }],
    },
    {
      name: "reports a direct JSON.parse cast return",
      code: "function decode(raw: string) { return JSON.parse(raw) as { id: string }; }",
      errors: [{ messageId: "assertedJsonParseCast" }],
    },
    {
      name: "reports a local alias cast return of JSON.parse",
      code: "function decode(raw: string) { const parsed = JSON.parse(raw); return parsed as { id: string }; }",
      errors: [{ messageId: "assertedJsonParseCast" }],
    },
    {
      name: "reports a cast-at-init JSON.parse variable that is returned",
      code: "function decode(raw: string) { const parsed = JSON.parse(raw) as { id: string }; return parsed; }",
      errors: [{ messageId: "assertedJsonParseCast" }],
    },
    {
      name: "reports returning null as T from a generic Promise<T> helper",
      code: "async function request<T>(res: Response, schema: { parse: (v: unknown) => T }): Promise<T> { if (res.status === 204) return null as T; return schema.parse(await res.json()); }",
      errors: [{ messageId: "assertedNullishGenericReturn" }],
    },
    {
      name: "reports returning undefined as T from a generic Promise<T> helper",
      code: "async function request<T>(res: Response, schema: { parse: (v: unknown) => T }): Promise<T> { if (res.status === 204) return undefined as T; return schema.parse(await res.json()); }",
      errors: [{ messageId: "assertedNullishGenericReturn" }],
    },
    {
      name: "reports once for (await response.json()) as T in a generic Promise<T> helper",
      code: "async function request<T>(res: Response): Promise<T> { return (await res.json()) as T; }",
      errors: [{ messageId: "assertedResponseCast" }],
    },
    {
      name: "reports once when a cast payload both reads an unvalidated field and is returned",
      code: "async function readJob(res: Response): Promise<Job> { const payload = (await res.json()) as Job; if (!res.ok) throw new Error(payload.error); return payload; }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "a then handler reads a field of its annotated payload",
      code: "fetch('/api/market').then((r) => r.json()).then((data: MarketReply) => { setIndex(data.market.index); });",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "a then handler without an annotation reads a field",
      code: "fetch('/api/market').then((r) => r.json()).then((d) => setCount(d.count));",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "several reads of one payload are reported once",
      code: "fetch('/api/market').then((r) => r.json()).then((data: MarketReply) => { if (cancelled) return; if (data.market) setMarket(data.market); setNames(data.names ?? []); });",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "a then handler on a typed response's own payload",
      code: "function load(response: Response) { return response.json().then((data) => data.index); }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "a then handler on the payload of an awaited fetch",
      code: "async function load() { return (await fetch('/api/market')).json().then((data) => data.index); }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "an async JSON callback",
      code: "fetch('/api/market').then(async (r) => r.json()).then((data) => setIndex(data.index));",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "an async JSON callback that throws on failure and casts the body",
      code: "fetch('/api/market').then(async (r) => { if (!r.ok) throw new Error('failed'); return (await r.json()) as Market; }).then((data) => setIndex(data.index));",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "a JSON callback that casts its promise",
      code: "fetch('/api/market').then((r) => r.json() as Promise<Market>).then((data) => setIndex(data.index));",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "a JSON callback that gives null for a failed response",
      code: "fetch('/api/market').then((r) => (r.ok ? r.json() : null)).then((data) => setIndex(data?.index ?? null));",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "a JSON callback that returns early for a failed response",
      code: "fetch('/api/market').then((r) => { if (!r.ok) return; return r.json(); }).then((data) => setIndex(data?.index));",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "a JSON callback that ignores values returned by nested functions",
      code: "fetch('/api/market').then((r) => { rows.forEach((row) => { return touch(row); }); return r.json(); }).then((data) => setIndex(data.index));",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "a JSON callback that handles a broken body itself",
      code: "fetch('/api/market').then((r) => r.json().catch(() => null)).then((data) => setIndex(data?.index));",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "function expressions as JSON callback and handler",
      code: "fetch('/api/market').then(function (r) { return r.json(); }).then(function (data) { setIndex(data.index); });",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "catch, finally and identity steps keep the payload",
      code: "fetch('/api/market').then((r) => r.json()).catch(() => null).finally(stop).then((value) => value).then((data) => setIndex(data?.index));",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "a rejection handler next to the payload handler",
      code: "fetch('/api/market').then((r) => r.json()).then((data) => setIndex(data.index), (error) => setError(error.message));",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "a then handler destructures its payload",
      code: "fetch('/api/market').then((r) => r.json()).then(({ index }: Market) => setIndex(index));",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "a then handler destructures a list payload",
      code: "fetch('/api/market').then((r) => r.json()).then(([first]) => setIndex(first));",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "a then handler checks only one destructured field",
      code: "fetch('/api/market').then((r) => r.json()).then(({ last, index }) => { if (typeof last === 'number') setIndex(index); });",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "a then handler with a default for its payload",
      code: "fetch('/api/market').then((r) => r.json()).then((data = {}) => setIndex(data.index));",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "a then handler destructures a payload with a default",
      code: "fetch('/api/market').then((r) => r.json()).then(({ index } = {}) => setIndex(index));",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "a then handler reads its payload in a nested function",
      code: "fetch('/api/market').then((r) => r.json()).then((data) => { setTimeout(() => { setIndex(data.index); }, 10); });",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "a then handler casts an unknown payload",
      code: "fetch('/api/market').then((r) => r.json()).then((data: unknown) => { const market = data as Market; setIndex(market.index); });",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "a check of one field doesn't cover another",
      code: "fetch('/api/market').then((r) => r.json()).then((d) => { if (ready && typeof d.last === 'number' && d.index > 0) seek(d.last); });",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "a check after the read doesn't cover it",
      code: "fetch('/api/market').then((r) => r.json()).then((d) => { if (d.last > 0 && typeof d.last === 'number' && ready) seek(1); });",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "a joined check that the field has the wrong type does not cover it",
      code: "fetch('/api/market').then((r) => r.json()).then((d) => { if (ready && typeof d.last !== 'number') seek(d.last); });",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "a rejecting check does not cover a destructured field read later",
      code: "fetch('/api/market').then((r) => r.json()).then(({ last }) => { if (typeof last !== 'number') return; defer(() => seek(last)); });",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "a joined check says nothing about the other branch",
      code: "fetch('/api/market').then((r) => r.json()).then((d) => { if (ready && typeof d.last === 'number') seek(1); else seek(d.last); });",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "an or after a field check does not protect its right operand",
      code: "fetch('/api/market').then((r) => r.json()).then((d) => { if (typeof d.last === 'number' || d.last > 0) seek(1); });",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "a check outside a nested function does not cover its reads",
      code: "fetch('/api/market').then((r) => r.json()).then((d) => { if (ready && typeof d.last === 'number') defer(() => seek(d.last)); });",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "either side of an or leaves the field unchecked",
      code: "fetch('/api/market').then((r) => r.json()).then((d) => { if (ready || typeof d.last === 'number') seek(d.last); });",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "a stable binding of the fetch promise",
      code: "const request = fetch('/api/market'); request.then((r) => r.json()).then((data) => setIndex(data.index));",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "an awaited fetch callback result",
      code: "async function f() { const d = await fetch('/api/market').then((r) => r.json()); setCount(d.count); setName(d.name); }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "an awaited fetch callback result read at once",
      code: "async function f() { return (await fetch('/api/market').then((r) => r.json())).count; }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "an awaited fetch callback result that is destructured",
      code: "async function f() { const { count } = await fetch('/api/market').then((r) => r.json()); setCount(count); }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "an assigned fetch callback result",
      code: "async function f() { let d; d = await fetch('/api/market').then((r) => r.json()); setCount(d.count); }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "a payload promise in a variable",
      code: "const body = fetch('/api/market').then((r) => r.json()); body.then((data: Market) => setIndex(data.index));",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "two handlers on one payload promise are reported once",
      code: "const body = fetch('/api/market').then((r) => r.json()); body.then((data) => setIndex(data.index)); body.then((data) => setName(data.name));",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "a payload promise in a variable with a recovery step",
      code: "async function f(r: Response) { const body = r.json(); const data = await body.catch(() => null); return data?.index; }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "a handler inside the fetch callback",
      code: "fetch('/api/market').then(async (r) => r.json().then((data: Market) => { setIndex(data.index); }));",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "a read inside the fetch callback",
      code: "fetch('/api/market').then(async (r) => { const data = await r.json(); setIndex(data.index); });",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "a JSON callback that rejects a failed response",
      code: "fetch('/api/market').then((r) => r.ok ? r.json() : Promise.reject(new Error('failed'))).then((data) => setIndex(data.index));",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "a JSON callback that gives an empty object for a failed response",
      code: "fetch('/api/market').then((r) => r.ok ? r.json() : {}).then((data) => setIndex(data.index));",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "a JSON callback that gives an empty list for a failed response",
      code: "fetch('/api/market').then((r) => r.ok ? r.json() : []).then((data) => setSize(data.length));",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "a cast that the JSON callback returns is the only report",
      code: "fetch('/api/market').then((r: Response) => r.json() as Promise<Market>).then((data) => { setIndex(data.index); setName(data.name); });",
      errors: [{ messageId: "assertedResponseCast" }],
    },
    {
      name: "a type argument that the JSON callback returns is the only report",
      code: "fetch('/api/market').then((r: Response) => r.json<Market>()).then((data) => setIndex(data.index));",
      errors: [{ messageId: "assertedResponseReturn" }],
    },
    {
      name: "a cast returned after a recovery step is the only report",
      code: "async function f() { const d = await fetch('/api/market').then((r: Response) => (r.json() as Promise<Market>).catch(() => null)); return d?.index; }",
      errors: [{ messageId: "assertedResponseCast" }],
    },
    {
      name: "an annotated response without a cast leaves the read to report",
      code: "fetch('/api/market').then((r: Response) => r.json()).then((data: Market) => setIndex(data.index));",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "a cast in one branch has no report of its own",
      code: "fetch('/api/market').then((r: Response) => r.ok ? (r.json() as Promise<Market>) : null).then((data) => setIndex(data?.index));",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "a cast payload handed on by the handler has one report",
      code: "const load = (r: Response) => (r.json() as Promise<Market>).then((data) => data);",
      errors: [{ messageId: "assertedResponseCast" }],
    },
    {
      name: "a check for the wrong type does not cover the operands after it",
      code: "async function f(r: Response) { const d = await r.json(); return typeof d.last !== 'number' && d.last > 0; }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "a joined rejecting check proves only its own field",
      code: "async function f(r: Response) { const d = await r.json(); if (typeof d.last !== 'number' || paused) return; seek(d.index); }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "another operand of a rejecting check reads an unchecked field",
      code: "async function f(r: Response) { const d = await r.json(); if (typeof d.last !== 'number' || d.index < 0) return; seek(d.last); }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "a joined check that does not leave proves nothing after it",
      code: "async function f(r: Response) { const d = await r.json(); if (typeof d.last !== 'number' || paused) warn(); seek(d.last); }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "a joined check does not cover the branch taken on failure",
      code: "async function f(r: Response) { const d = await r.json(); if (typeof d.last !== 'number' || paused) seek(d.last); }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "a rejecting check that needs both operands proves nothing after it",
      code: "async function f(r: Response) { const d = await r.json(); if (typeof d.last !== 'number' && paused) return; seek(d.last); }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "a nullish operand is no check",
      code: "async function f(r: Response) { const d = await r.json(); return typeof d.last !== 'number' ?? d.last; }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "leaving on the right type proves the wrong one",
      code: "async function f(r: Response) { const d = await r.json(); if (typeof d.last === 'number' || paused) return; seek(d.last); }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "a parse method of an awaited payload is a field",
      code: "async function f(r: Response) { const d = await r.json(); return d.parse(x); }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "a then method of an awaited payload is a field",
      code: "async function f(r: Response) { const d = await r.json(); return d.then(x); }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "a catch method of an awaited payload is a field",
      code: "async function f(r: Response) { const d = await r.json(); return d.catch(x); }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "a parse method of an unawaited body is a field",
      code: "function f(r: Response) { const body = r.json(); return body.parse(x); }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "a body promise replaced later is not followed",
      code: "function f(r: Response) { let body = r.json(); body = r.json(); return body.then(x); }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "a promise of parsed text is no promise",
      code: "function f(raw: string) { const body = JSON.parse(raw); return body.then(x); }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "a claimed type after a recovery step on a body promise",
      code: "function f(r: Response) { const b = r.json(); return b.catch(() => null) as Promise<Market>; }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "a recovered body promise returned as the type parameter",
      code: "function f<T>(r: Response): Promise<T> { const b = r.json(); return b.catch(() => null); }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "a claimed type after a recovery step on a request body",
      code: "const f = (r: Request) => { const b = r.json(); return b.finally(stop) as Promise<Market>; };",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "a new payload in the checked branch",
      code: "async function f(r: Response) { let m = await r.json(); if (ready && typeof m.a === 'number') { m = await r.json(); seek(m.a); } }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "a write to the checked field in the branch",
      code: "async function f(r: Response) { const d = await r.json(); if (ready && typeof d.a === 'number') { d.a = other(); seek(d.a); } }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "a write below the checked field in the branch",
      code: "async function f(r: Response) { const d = await r.json(); if (ready && Array.isArray(d.a)) { d.a[0] = other(); seek(d.a); } }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "a write after a joined rejecting check",
      code: "async function f(r: Response) { const d = await r.json(); if (!ready || typeof d.a !== 'number') return; d.a = other(); seek(d.a); }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "text decoded again into the checked variable",
      code: "async function f(r: Response) { let d = await r.json(); if (typeof d === 'string' && d.startsWith('{')) { d = JSON.parse(d); seek(d.count); } }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "a check of an outer variable with the same name",
      code: "async function f(r: Response) { const d: unknown = 'x'; if (typeof d === 'string' && r.ok) { const d = await r.json(); seek(d.count); } }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "a check of an outer object's field with the same names",
      code: "async function f(r: Response) { const d = load(); if (typeof d.a === 'string' && r.ok) { const d = await r.json(); seek(d.a); } }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "a list check does not prove the elements",
      code: "async function f(r: Response) { const d = await r.json(); return Array.isArray(d) && d[0].name; }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "a list check of a field does not prove the elements",
      code: "async function f(r: Response) { const d = await r.json(); return Array.isArray(d.rows) && d.rows[0].name; }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "a test for undefined proves nothing",
      code: "async function f(r: Response) { const d = await r.json(); return typeof d.a === 'undefined' && d.a.b; }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "a dynamic field is not the checked one",
      code: "async function f(r: Response) { const d = await r.json(); return typeof d[key] === 'number' && d[other] > 0; }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "a guard call that fails does not cover the operands after it",
      code: "async function f(r: Response) { const d = await r.json(); return !isMarket(d) && d.index > 0; }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "a guard call on another value",
      code: "async function f(r: Response) { const d = await r.json(); return isMarket(other) && d.index > 0; }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "a promise method that is not called is a read",
      code: "function f(r: Response) { const body = r.json(); return body.then; }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "a type argument on a Hono body",
      code: "import { Hono } from 'hono'; const app = new Hono(); app.post('/a', async (c) => { const body = await c.req.json<{ name?: string }>(); return c.json(body.name); });",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "a cast Hono body",
      code: "import { Hono } from 'hono'; const app = new Hono(); app.post('/a', async (c) => { const body = (await c.req.json()) as { name?: string }; return c.json(body.name); });",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "a cast Hono body with a fallback for malformed JSON",
      code: "import { Hono } from 'hono'; const app = new Hono(); app.post('/a', async (c) => { const body = (await c.req.json().catch(() => ({}))) as { name?: string }; return c.json(body.name); });",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "a Hono body assigned inside try",
      code: "import { Hono } from 'hono'; const app = new Hono(); app.post('/a', async (c) => { let body: Payload; try { body = await c.req.json<Payload>(); } catch { return c.text('bad', 400); } return c.json(body.name); });",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "a destructured Hono body",
      code: "import { Hono } from 'hono'; const app = new Hono(); app.post('/a', async (c) => { const { name } = await c.req.json(); return c.json(name); });",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "a handler typed with Hono's Context",
      code: "import type { Context } from 'hono'; export async function save(c: Context<AppEnv>) { const body = await c.req.json<{ name: string }>(); return c.json(body.name); }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "the request of a Hono context kept in a constant",
      code: "import { Hono } from 'hono'; const app = new Hono(); app.post('/a', async (c) => { const request = c.req; const body = await request.json(); return c.json(body.name); });",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "a body in an OpenAPIHono handler",
      code: "import { OpenAPIHono } from '@hono/zod-openapi'; const app = new OpenAPIHono(); app.openapi(route, async (c) => { const body = await c.req.json(); return c.json(body.name); });",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "a handler typed with a local alias of Hono's Context",
      code: "import type { Context } from 'hono'; type Ctx = Context<{ Bindings: Env }>; export async function save(c: Ctx) { let body: Payload; try { body = await c.req.json<Payload>(); } catch { return c.text('bad', 400); } return c.json(body.name); }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "a NextRequest parameter with a named import",
      code: "import { NextRequest } from 'next/server'; export async function POST(req: NextRequest) { const body = await req.json(); return body.name; }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "a NextRequest parameter with a type-only import",
      code: "import type { NextRequest } from 'next/server'; export async function POST(req: NextRequest) { const body = await req.json(); return body.name; }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "a NextRequest parameter with an inline type import",
      code: "import { type NextRequest } from 'next/server'; export async function POST(req: NextRequest) { const body = await req.json(); return body.name; }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "a NextRequest parameter with an aliased import",
      code: "import { NextRequest as Req } from 'next/server'; export async function POST(req: Req) { const body = await req.json(); return body.name; }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "a NextRequest parameter with a namespace import",
      code: "import * as nextServer from 'next/server'; export async function POST(req: nextServer.NextRequest) { const body = await req.json(); return body.name; }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "a NextRequest parameter with a type-only namespace import",
      code: "import type * as nextServer from 'next/server'; export async function POST(req: nextServer.NextRequest) { const body = await req.json(); return body.name; }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "a Readonly and parenthesized NextRequest parameter",
      code: "import type { NextRequest } from 'next/server'; export async function POST(req: Readonly<(NextRequest)>) { const body = await req.json(); return body.name; }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "a NextRequest parameter through a local non-generic type alias",
      code: "import type { NextRequest } from 'next/server'; type AppRequest = NextRequest; type WrappedRequest = Readonly<AppRequest>; export async function POST(req: WrappedRequest) { const body = await req.json(); return body.name; }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "new NextRequest value construction",
      code: "import { NextRequest } from 'next/server'; async function f() { const req = new NextRequest('https://example.com'); const body = await req.json(); return body.id; }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "new namespace NextRequest value construction",
      code: "import * as nextServer from 'next/server'; async function f() { const req = new nextServer.NextRequest('https://example.com'); const body = await req.json(); return body.id; }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "clone() on a NextRequest, Request, and Response",
      code: "import type { NextRequest } from 'next/server'; export async function POST(req: NextRequest) { const body = await req.clone().json(); return body.name; }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "clone() stored in a local variable before json()",
      code: "async function f(res: Response) { const copy = res.clone(); const body = await copy.json(); return body.id; }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "typed json return through res.clone()",
      code: "async function load(res: Response) { return res.clone().json<Item>(); }",
      errors: [{ messageId: "assertedResponseReturn" }],
    },
    {
      name: "catch fallback assignment does not clear try-block payload taint",
      code: "async function f(req: Request) { let body: { name?: string }; try { body = await req.json(); } catch { body = {}; } return body.name; }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "let response assigned inside try from fetch",
      code: "async function f() { let res: Response; try { res = await fetch('/items'); } catch { return null; } const body = await res.json(); return body.id; }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "let response initialized to null and assigned from fetch",
      code: "async function f() { let res: Response | null = null; res = await fetch('/items'); const body = await res.json(); return body.id; }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "never-reassigned let response from fetch",
      code: "async function f() { let res = await fetch('/items'); const body = await res.json(); return body.id; }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "nullish coalescing empty-object fallback preserves unvalidated payload",
      code: "async function f(req: Request) { const body = (await req.json()) ?? {}; return body.name; }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "logical-or empty-object fallback preserves unvalidated payload",
      code: "async function f(req: Request) { const body = (await req.json()) || {}; return body.name; }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "conditional expression with null alternate preserves unvalidated payload",
      code: "async function f(r: Response) { const body = r.ok ? await r.json() : null; return body?.name; }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "conditional expression with null consequent preserves unvalidated payload",
      code: "async function f(r: Response) { const body = !r.ok ? null : await r.json(); return body?.name; }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "nullish fallback on an already-tracked payload alias preserves taint",
      code: "async function f(r: Response) { const raw = await r.json(); const body = raw ?? {}; return body.name; }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "Boolean() coercion does not validate a payload",
      code: "async function f(r: Response) { const body = await r.json(); if (Boolean(body)) return body.id; }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "Object() coercion does not validate a payload",
      code: "async function f(r: Response) { const body = await r.json(); if (Object(body)) return body.id; }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "String() coercion does not validate a payload",
      code: "async function f(r: Response) { const body = await r.json(); if (String(body)) return body.id; }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "Array.isArray in an if branch does not validate element access",
      code: "async function f(r: Response) { const d = await r.json(); if (Array.isArray(d)) return d[0].name; }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "Array.isArray early-return guard does not validate element access",
      code: "async function f(r: Response) { const d = await r.json(); if (!Array.isArray(d)) return; return d[0].name; }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "Array.isArray on a field in an if branch does not validate element access",
      code: "async function f(r: Response) { const d = await r.json(); if (Array.isArray(d.rows)) return d.rows[0].name; }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "plain if check on a shadowed outer variable does not validate inner payload",
      code: "async function f(r: Response) { const d: unknown = 'x'; if (typeof d === 'string') { const d = await r.json(); seek(d.count); } }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "plain if check on a shadowed outer field does not validate inner payload field",
      code: "async function f(r: Response) { const d = load(); if (typeof d.a === 'string') { const d = await r.json(); seek(d.a); } }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "intervening variable write invalidates a plain if branch check",
      code: "async function f(r: Response) { let d = await r.json(); if (typeof d === 'string') { d = await r.json(); seek(d.count); } }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "intervening member write invalidates a plain if branch check",
      code: "async function f(r: Response) { const d = await r.json(); if (typeof d.a === 'string') { d.a = other(); seek(d.a); } }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "intervening member write invalidates a preceding rejecting guard",
      code: "async function f(r: Response) { const d = await r.json(); if (typeof d.a !== 'string') return; d.a = other(); seek(d.a); }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "typeof === undefined in a plain if branch proves no shape",
      code: "async function f(r: Response) { const d = await r.json(); if (typeof d.a === 'undefined') seek(d.a.b); }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "typeof !== undefined in a plain if branch proves no shape",
      code: "async function f(r: Response) { const d = await r.json(); if (typeof d.a !== 'undefined') seek(d.a); }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "negated typeof === undefined proves no shape",
      code: "async function f(r: Response) { const d = await r.json(); if (!(typeof d.a === 'undefined')) seek(d.a); }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "Array.isArray does not validate calling an element",
      code: "async function f(r: Response) { const d = await r.json(); if (Array.isArray(d)) return d[0](); }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "Array.isArray does not validate destructuring an element",
      code: "async function f(r: Response) { const d = await r.json(); if (Array.isArray(d)) { const { name } = d[0]; return name; } }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "destructuring followed by member read on a tracked payload reports only once",
      code: "async function f(r: Response) { const body = await r.json(); const { a } = body; return [a, body.b]; }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "assignment destructuring followed by member read on a tracked payload reports only once",
      code: "async function f(r: Response) { const body = await r.json(); let a; ({ a } = body); return [a, body.b]; }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "alias created outside a non-dominating guard branch remains unvalidated",
      code: "async function f(r: Response) { const raw = await r.json(); if (isUser(raw)) consume(raw); const user = raw; return user.id; }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "direct property access on nullish-coalesced raw payload expression",
      code: "async function f(req: Request) { return ((await req.json().catch(() => null)) ?? {}).id; }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "direct property access on conditional JSON.parse expression",
      code: "function f(text: string) { return (text ? JSON.parse(text) : null)?.error; }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "let response with null assignment in catch still tracks fetch provenance",
      code: "async function f() { let res: Response | null = null; try { res = await fetch('/items'); } catch { res = null; } if (!res) return null; const body = await res.json(); return body.id; }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "NextRequest intersection type is recognized",
      code: "import type { NextRequest } from 'next/server'; export async function POST(req: NextRequest & { userId: string }) { const body = await req.json(); return body.name; }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "NextRequest union with Request is recognized",
      code: "import type { NextRequest } from 'next/server'; export async function POST(req: NextRequest | Request) { const body = await req.json(); return body.name; }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "NextRequest union with undefined is recognized",
      code: "import type { NextRequest } from 'next/server'; export async function POST(req: NextRequest | undefined) { if (!req) return null; const body = await req.json(); return body.name; }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "parseInt does not register as a payload validator",
      code: "async function f(r: Response) { const body = await r.json(); if (parseInt(body)) return body.id; }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "parseFloat does not register as a payload validator",
      code: "async function f(r: Response) { const body = await r.json(); parseFloat(body); return body.id; }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "decodeURIComponent does not register as a payload validator",
      code: "async function f(r: Response) { const body = await r.json(); decodeURIComponent(body); return body.id; }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "isNaN and isFinite do not register as payload validators",
      code: "async function f(r: Response) { const body = await r.json(); if (!isNaN(body) && isFinite(body)) return body.id; }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
    {
      name: "parseInt on a payload field is not a validation read",
      code: "async function f(r: Response) { const body = await r.json(); return parseInt(body.count, 10); }",
      errors: [{ messageId: "unparsedJsonAccess" }],
    },
  ],
});
