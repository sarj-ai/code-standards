// vitest: shared-module-graph
import rule from "../../src/rules/prefer-schema-for-api-payload.js";
import { ruleTester } from "./_tester.js";

ruleTester().run("prefer-schema-for-api-payload", rule, {
  valid: [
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
  ],
});
