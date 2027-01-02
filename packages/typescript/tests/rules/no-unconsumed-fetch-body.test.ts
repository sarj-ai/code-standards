import rule from "../../src/rules/no-unconsumed-fetch-body.js";
import { ruleTester } from "./_tester.js";

const valid = (name: string, code: string, filename = "src/server/client.ts") => ({ name, code, filename });
const invalid = (name: string, code: string, filename = "src/server/client.ts") => ({
  name,
  code,
  filename,
  errors: [{ messageId: "unconsumed" as const }],
});

const spreadChain = (base: string) => [
  `const o0 = ${base};`,
  ...Array.from({ length: 60 }, (_, index) => `const o${index + 1} = { ...o${index}, ...o${index} };`),
].join("\n");

const bodyAliasChain = (count: number) => [
  "const b0 = res.body;",
  ...Array.from({ length: count }, (_, index) => `const b${index + 1} = b${index};`),
  `await b${count}?.cancel();`,
].join("\n");

const guardDagChain = (count: number) => [
  "const g0 = res.status === 204;",
  ...Array.from({ length: count }, (_, index) => `const g${index + 1} = g${index} && g${index};`),
].join("\n");

ruleTester().run("no-unconsumed-fetch-body", rule, {
  valid: [
    valid("consumed with text before branch", `async function f(url: string) {
      const res = await fetch(url);
      const body = await res.text();
      if (!res.ok) return null;
      return body;
    }`),
    valid("consumed with json", `async function f(url: string) {
      const res = await fetch(url);
      return await res.json();
    }`),
    valid("consumed with arrayBuffer", `async function f(url: string) {
      const res = await fetch(url);
      return await res.arrayBuffer();
    }`),
    valid("consumed with bytes", `async function f(url: string) {
      const res = await fetch(url);
      return await res.bytes();
    }`),
    valid("consumed with blob", `async function f(url: string) {
      const res = await fetch(url);
      return await res.blob();
    }`),
    valid("consumed with formData", `async function f(url: string) {
      const res = await fetch(url);
      return await res.formData();
    }`),
    valid("direct ObjectPattern destructure with cancel", `async function f(url: string) {
      const { ok, status, body } = await fetch(url);
      if (!ok) {
        await body?.cancel();
        return status;
      }
      await body?.cancel();
      return status;
    }`),
    valid("loop break with let declared in outer if block", `async function f(flag: boolean, url: string) {
      if (flag) {
        let res: Response | undefined;
        for (let i = 0; i < 3; i++) {
          res = await fetch(url);
          if (res.ok) break;
          await res.body?.cancel();
        }
        if (!res) return null;
        return await res.json();
      }
      return null;
    }`),
    valid("for (; true; ) loop consuming response", `async function f(url: string) {
      const res = await fetch(url);
      for (; true; ) {
        return await res.json();
      }
    }`),
    valid("Set with as const array for no-body statuses", `const EMPTY = new Set([204, 304] as const);
    async function f(url: string) {
      const res = await fetch(url);
      if (EMPTY.has(res.status)) return null;
      return await res.json();
    }`),
    valid("new Request with HEAD method", `async function f(url: string) {
      const res = await fetch(new Request(url, { method: "HEAD" }));
      return res.ok;
    }`),
    valid("new Request with no-cors mode", `async function f(url: string) {
      const res = await fetch(new Request(url, { mode: "no-cors" }));
      return res.type;
    }`),
    valid("new Request with relative URL outside server modules", `async function f() {
      const res = await fetch(new Request("/api/users"));
      if (!res.ok) return null;
      return await res.json();
    }`, "src/clients/users.ts"),
    valid("conditional blob/withBase URL outside server modules", `declare function withBase(p: string): string;
    async function f(src: string) {
      const res = await fetch(/^(?:blob|data):/u.test(src) ? src : withBase(src));
      return res.ok ? await res.blob() : null;
    }`, "src/clients/photo.ts"),
    valid("skipped when file uses import.meta.env", `const API = import.meta.env.VITE_API_URL as string;
    async function f(id: string) {
      const res = await fetch(\`\${API}/users/\${id}\`);
      if (!res.ok) throw new Error("failed");
      return await res.json();
    }`, "src/lib/api.ts"),
    valid("skipped when file uses URL.createObjectURL", `async function f(url: string) {
      const res = await fetch(url);
      if (!res.ok) throw new Error("failed");
      return URL.createObjectURL(await res.blob());
    }`, "src/lib/download.ts"),
    valid("skipped when file uses FileReader", `async function f(url: string) {
      const res = await fetch(url);
      if (!res.ok) return null;
      const reader = new FileReader();
      reader.readAsDataURL(await res.blob());
      return reader;
    }`, "src/lib/reader.ts"),
    valid("skipped when file imports react or next/navigation", `import { useRouter } from "next/navigation";
    async function f(url: string) {
      void useRouter;
      const res = await fetch(url);
      if (!res.ok) return null;
      return await res.json();
    }`, "src/lib/nav.ts"),
    valid("skipped unproved file inside apps/web", `async function f(url: string) {
      const res = await fetch(url);
      if (!res.ok) throw new Error("failed");
      return await res.json();
    }`, "products/app/apps/web/src/clients/helper.ts"),
    valid("generic api.fetch method is not treated as Worker binding", `async function f(api: { fetch(u: string): Promise<Response> }, url: string) {
      const res = await api.fetch(url);
      if (!res.ok) return null;
      return await res.json();
    }`),
    valid("Map.get().fetch() is not treated as Durable Object binding", `async function f(clients: Map<string, { fetch(q: string): Promise<{ ok: boolean; value: string }> }>, id: string) {
      const res = await clients.get(id)!.fetch("q");
      if (!res.ok) return null;
      return res.value;
    }`),
    valid("non-DO grpcStub.fetch() is not treated as Durable Object stub", `async function f(grpcStub: { fetch(id: string): Promise<{ ok: boolean; data: string }> }, id: string) {
      const res = await grpcStub.fetch(id);
      if (!res.ok) return null;
      return res.data;
    }`),
    valid("while retry cancels previous body before refetching", `async function f(url: string) {
      let res = await fetch(url);
      let attempt = 0;
      while (res.status === 429 && attempt < 3) {
        await res.body?.cancel();
        attempt += 1;
        res = await fetch(url);
      }
      return await res.json();
    }`),
    valid("for redirect loop cancels body before refetching", `async function f(url: string) {
      let res = await fetch(url, { redirect: "manual" });
      for (let i = 0; i < 5 && res.status >= 300 && res.status < 400; i++) {
        const next = res.headers.get("location");
        if (!next) break;
        await res.body?.cancel();
        res = await fetch(next, { redirect: "manual" });
      }
      return await res.text();
    }`),
    valid("for-of loop cancels previous response at top before refetching", `async function f(urls: readonly string[]) {
      let res: Response | null = null;
      for (const u of urls) {
        if (res) await res.body?.cancel();
        res = await fetch(u);
        if (res.ok) break;
      }
      if (!res) return null;
      return await res.text();
    }`),
    valid("Set constructed from const array of no-body statuses", `const EMPTY_CODES = [204, 205, 304] as const;
    const STATUS_SET = new Set<number>(EMPTY_CODES);
    async function f(url: string) {
      const res = await fetch(url);
      if (STATUS_SET.has(res.status)) return null;
      return await res.json();
    }`),
    valid("local variable initialized via nullish/ternary handoff of res or res.body", `async function f(url: string, flag: boolean, fallback: Response, empty: ReadableStream) {
      const r1 = await fetch(url);
      const chosen = r1 ?? fallback;
      const r2 = await fetch(url);
      const picked = flag ? r2 : fallback;
      const r3 = await fetch(url);
      const stream = r3.body ?? empty;
      return [chosen, picked, stream];
    }`),
    valid("globalThis.Request and nested Request with HEAD method", `async function f(url: string) {
      const r1 = await fetch(new globalThis.Request(url, { method: "HEAD" }));
      const r2 = await fetch(new Request(new Request(url, { method: "HEAD" })));
      return r1.ok && r2.ok;
    }`),
    valid("Cloudflare Workers webSocket upgrade property settles response", `async function f(url: string) {
      const res = await fetch(url);
      const ws = (res as Response & { webSocket?: { accept(): void } }).webSocket;
      if (ws) { ws.accept(); return; }
      return await res.text();
    }`),
    valid("destructuring rest hands off response", `async function f(url: string) {
      const { ok, ...rest } = await fetch(url);
      return { ok, rest };
    }`),
    valid("reversed comparison 200 > res.status is a 1xx no-body guard", `async function f(url: string) {
      const res = await fetch(url);
      if (200 > res.status) return null;
      return await res.json();
    }`),
    valid("multi-declarator variable declaration consumes in sibling initializer", `async function f(url: string) {
      const res = await fetch(url), body = await res.text();
      if (!res.ok) return null;
      return body;
    }`),
    valid("consumed with getReader", `async function f(url: string) {
      const res = await fetch(url);
      if (!res.body) return null;
      const reader = res.body.getReader();
      return reader.read();
    }`),
    valid("consumed with pipeTo", `async function f(url: string, dest: WritableStream) {
      const res = await fetch(url);
      if (!res.body) return;
      await res.body.pipeTo(dest);
    }`),
    valid("consumed with pipeThrough", `async function f(url: string, tf: TransformStream) {
      const res = await fetch(url);
      if (!res.body) return null;
      return res.body.pipeThrough(tf);
    }`),
    valid("consumed with for await", `async function f(url: string) {
      const res = await fetch(url);
      if (!res.body) return;
      for await (const chunk of res.body) console.log(chunk);
    }`),
    valid("cancelled on early return", `async function f(url: string) {
      const res = await fetch(url);
      if (!res.ok) {
        await res.body?.cancel();
        return null;
      }
      return await res.json();
    }`),
    valid("cancelled with catch chain", `async function f(url: string) {
      const res = await fetch(url);
      if (!res.ok) {
        await res.body?.cancel().catch(() => undefined);
        return null;
      }
      return await res.json();
    }`),
    valid("cancelled inside Promise.allSettled", `async function f(url: string) {
      const res = await fetch(url);
      if (!res.ok) {
        await Promise.allSettled([res.body?.cancel()]);
        return null;
      }
      return await res.json();
    }`),
    valid("cancelled with if (res.body) guard", `async function f(url: string) {
      const res = await fetch(url);
      if (!res.ok) {
        if (res.body) await res.body.cancel();
        return null;
      }
      return await res.json();
    }`),
    valid("cancelled with if (!res.bodyUsed) guard", `async function f(url: string) {
      const res = await fetch(url);
      if (!res.ok) {
        if (!res.bodyUsed) await res.body?.cancel();
        return null;
      }
      return await res.json();
    }`),
    valid("cancelled with logical-and guard", `async function f(url: string) {
      const res = await fetch(url);
      if (!res.ok) {
        res.body && (await res.body.cancel());
        return null;
      }
      return await res.json();
    }`),
    valid("cancelled in enclosing finally", `async function f(url: string) {
      const res = await fetch(url);
      let consumed = false;
      try {
        if (!res.ok) return null;
        const data = await res.json();
        consumed = true;
        return data;
      } finally {
        if (!consumed) await res.body?.cancel();
      }
    }`),
    valid("assigned in try and cancelled in finally", `async function f(url: string) {
      let res: Response | null = null;
      try {
        res = await fetch(url);
        if (!res.ok) return null;
        return await res.json();
      } finally {
        await res?.body?.cancel();
      }
    }`),
    valid("thrown in try and cancelled in catch", `async function f(url: string) {
      const res = await fetch(url);
      try {
        if (!res.ok) throw new Error("bad");
        return await res.json();
      } catch (err) {
        await res.body?.cancel();
        throw err;
      }
    }`),
    valid("error body read inside try catch", `async function f(url: string) {
      const res = await fetch(url);
      if (!res.ok) {
        let msg = "";
        try { msg = await res.text(); } catch {}
        throw new Error(msg);
      }
      return await res.json();
    }`),
    valid("handed off by returning res", `async function f(url: string) {
      const res = await fetch(url);
      if (!res.ok) return res;
      return await res.json();
    }`),
    valid("handed off to helper on error", `async function f(url: string) {
      const res = await fetch(url);
      if (!res.ok) throw await readError(res);
      return await res.json();
    }`),
    valid("handed off to new Response(res.body)", `async function f(url: string) {
      const res = await fetch(url);
      return new Response(res.body, { status: res.status });
    }`),
    valid("handed off to outer variable", `let saved: Response | null = null;
    async function f(url: string) {
      const res = await fetch(url);
      saved = res;
    }`),
    valid("handed off in returned object", `async function f(url: string) {
      const res = await fetch(url);
      return { res };
    }`),
    valid("body alias cancelled before early return", `async function f(url: string) {
      const res = await fetch(url);
      const body = res.body;
      if (!res.ok) {
        await body?.cancel();
        return null;
      }
      return await res.json();
    }`),
    valid("HEAD method uppercase", `async function f(url: string) {
      const res = await fetch(url, { method: "HEAD" });
      return res.ok;
    }`),
    valid("HEAD method lowercase via const", `async function f(url: string) {
      const method = "head";
      const res = await fetch(url, { method });
      return res.headers.get("etag");
    }`),
    valid("no-cors mode", `async function f(url: string) {
      const res = await fetch(url, { mode: "no-cors" });
      return res.type;
    }`),
    valid("keepalive browser beacon", `async function f(url: string) {
      const res = await fetch(url, { method: "POST", keepalive: true });
      return res.ok;
    }`, "src/clients/beacon.ts"),
    valid("browser credentials same-origin", `async function f(endpoint: string) {
      const res = await fetch(endpoint, { method: "POST", credentials: "same-origin" });
      if (!res.ok) throw new Error("failed");
      return await res.json();
    }`, "src/clients/api.ts"),
    valid("skipped when file references navigator outside server paths", `async function f(url: string) {
      await navigator.locks.request("pin", async () => {
        const res = await fetch(url, { method: "PUT" });
        if (!res.ok) throw new Error("failed");
      });
    }`, "src/clients/pin.ts"),
    valid("skipped relative base-path helper appPath outside server modules", `async function f() {
      const res = await fetch(appPath("/api/pins"));
      if (!res.ok) throw new Error("failed");
      return await res.json();
    }`, "src/clients/pins.ts"),
    valid("skipped relative base-path helper withBase outside server modules", `async function f(path: string) {
      const res = await fetch(withBase(path));
      if (!res.ok) return null;
      return await res.json();
    }`, "src/clients/portal.ts"),
    valid("204 status guard", `async function f(url: string) {
      const res = await fetch(url);
      if (res.status === 204) return null;
      return await res.json();
    }`),
    valid("205, 304, 101 status guards", `async function f(url: string) {
      const res = await fetch(url);
      if (res.status === 205 || res.status === 304 || res.status === 101) return null;
      return await res.json();
    }`),
    valid("1xx status guard", `async function f(url: string) {
      const res = await fetch(url);
      if (res.status < 200) return null;
      return await res.json();
    }`),
    valid("NO_BODY_STATUSES.has guard", `async function f(url: string) {
      const res = await fetch(url);
      if (NO_BODY_STATUSES.has(res.status)) return null;
      return await res.json();
    }`),
    valid("array includes null-body status guard", `async function f(url: string) {
      const res = await fetch(url);
      if ([204, 304].includes(res.status)) return null;
      return await res.json();
    }`),
    valid("switch on res.status with 204 and 304", `async function f(url: string) {
      const res = await fetch(url);
      switch (res.status) {
        case 204:
        case 304:
          return null;
        default:
          return await res.json();
      }
    }`),
    valid("ternary with 204 guard", `async function f(url: string) {
      const res = await fetch(url);
      return res.status === 204 ? null : await res.json();
    }`),
    valid("null response guard after catch", `async function f(url: string) {
      const res = await fetch(url).catch(() => null);
      if (!res) return null;
      return await res.json();
    }`),
    valid("bare discarded fetch owned by another rule", `async function f(url: string) {
      await fetch(url, { method: "POST" });
    }`),
    valid("shadowed local fetch", `async function f(fetch: (u: string) => Promise<Response>, url: string) {
      const res = await fetch(url);
      if (!res.ok) return null;
      return await res.json();
    }`),
    valid("reassigned after cancel", `async function f(u1: string, u2: string) {
      let res = await fetch(u1);
      if (res.status === 401) {
        await res.body?.cancel();
        res = await fetch(u2);
      }
      return await res.json();
    }`),
    valid("assigned in both if/else branches and consumed after", `async function f(flag: boolean, u1: string, u2: string) {
      let res: Response;
      if (flag) {
        res = await fetch(u1);
      } else {
        res = await fetch(u2);
      }
      return await res.json();
    }`),
    valid("skipped in tsx file", `async function f(url: string) {
      const res = await fetch(url);
      if (!res.ok) return null;
      return await res.json();
    }`, "src/view.tsx"),
    valid("skipped with use client directive", `"use client";
    async function f(url: string) {
      const res = await fetch(url);
      if (!res.ok) return null;
      return await res.json();
    }`, "src/lib/api.ts"),
    valid("skipped in components directory", `async function f(url: string) {
      const res = await fetch(url);
      if (!res.ok) return null;
      return await res.json();
    }`, "src/components/profile.ts"),
    valid("skipped in hooks directory", `async function f(url: string) {
      const res = await fetch(url);
      if (!res.ok) return null;
      return await res.json();
    }`, "src/hooks/use-profile.ts"),
    valid("skipped when file references window outside server paths", `async function f(url: string) {
      const origin = window.location.origin;
      const res = await fetch(origin + url);
      if (!res.ok) return null;
      return await res.json();
    }`, "src/lib/client.ts"),
    valid("skipped relative URL outside server modules", `async function f() {
      const res = await fetch("/api/profile");
      if (!res.ok) return null;
      return await res.json();
    }`, "src/lib/client.ts"),
    valid("skipped relative template URL outside server modules", `async function f(id: string) {
      const res = await fetch(\`/api/users/\${id}\`);
      if (!res.ok) return null;
      return await res.json();
    }`, "src/lib/client.ts"),
    valid("skipped in test file", `async function f(url: string) {
      const res = await fetch(url);
      if (!res.ok) return null;
      return await res.json();
    }`, "src/server/client.test.ts"),
    valid("skipped in generated file", `async function f(url: string) {
      const res = await fetch(url);
      if (!res.ok) return null;
      return await res.json();
    }`, "src/generated/client.ts"),
    valid("deep doubling spread init chain with HEAD stays fast", `async function f(url: string) {
      ${spreadChain('{ method: "HEAD" }')}
      const res = await fetch(url, o60);
      return res.ok;
    }`),
    valid("deep flat body alias chain does not overflow stack", `async function f(url: string) {
      const res = await fetch(url);
      ${bodyAliasChain(4000)}
    }`),
    valid("deep binary chain with import.meta comment does not overflow stack", `// import.meta
    async function f(url: string) {
      const sum = ${Array.from({ length: 1500 }, () => "1").join(" + ")};
      void sum;
      const res = await fetch(url);
      return await res.text();
    }`, "src/lib/math.ts"),
    valid("deep doubling boolean guard const DAG stays fast", `async function f(url: string) {
      const res = await fetch(url);
      ${guardDagChain(60)}
      if (g60) return null;
      return await res.json();
    }`),
    valid("top-level await fetch consumed and exported", `const res = await fetch("https://example.com/data");
    export const data = await res.json();`),
    valid("top-level exported fetch response hands off ownership", `export const res = await fetch("https://example.com/stream");`),
    valid("same-file wrapper returning parsed JSON is not treated as Response wrapper", `async function fetchJson(url: string) {
      const res = await fetch(url);
      return await res.json();
    }
    export async function load(url: string) {
      const data = await fetchJson(url);
      if (!data) return null;
      return data;
    }`),
    valid("Promise.all responses settled on every exit", `async function f(u1: string, u2: string) {
      const [r1, r2] = await Promise.all([fetch(u1), fetch(u2)]);
      if (!r1.ok || !r2.ok) {
        await Promise.allSettled([r1.body?.cancel(), r2.body?.cancel()]);
        return null;
      }
      return [await r1.json(), await r2.json()];
    }`),
    valid("fetch with finally chain consumed on all paths", `async function f(url: string) {
      const res = await fetch(url).finally(() => undefined);
      if (!res.ok) {
        await res.body?.cancel();
        return null;
      }
      return await res.json();
    }`),
    valid("res.body.locked guard before cancel", `async function f(url: string) {
      const res = await fetch(url);
      if (!res.ok) {
        if (res.body && !res.body.locked) {
          await res.body.cancel();
        }
        return null;
      }
      return await res.json();
    }`),
    valid("boolean const guard for no-body statuses", `async function f(url: string) {
      const res = await fetch(url);
      const isNoBody = res.status === 204 || res.status === 304;
      if (isNoBody) return null;
      return await res.json();
    }`),
    valid("as const status object member in no-body guard", `const HTTP = { NO_CONTENT: 204, NOT_MODIFIED: 304 } as const;
    async function f(url: string) {
      const res = await fetch(url);
      if (res.status === HTTP.NO_CONTENT || res.status === HTTP.NOT_MODIFIED) return null;
      return await res.json();
    }`),
    valid("for-in loop header consumes response", `async function f(url: string) {
      const res = await fetch(url);
      const keys: string[] = [];
      for (const k in (await res.json()) as Record<string, unknown>) keys.push(k);
      return keys;
    }`),
    valid("while loop header consumes response", `async function f(url: string) {
      const res = await fetch(url);
      while ((await res.text()).length > 0) return true;
      return false;
    }`),
    valid("for loop init and test headers consume response", `async function f(url: string) {
      const r1 = await fetch(url);
      for (let i = (await r1.text()).length; i < 0; i++) return i;
      const r2 = await fetch(url);
      for (let i = 0; i < (await r2.text()).length; i++) return i;
      return 0;
    }`),
    valid("truthy constant while (1) loop consumes response", `async function f(url: string) {
      const res = await fetch(url);
      while (1) {
        return await res.json();
      }
    }`),
    valid("labeled break exiting inner block settles response after label", `async function f(url: string, flag: boolean) {
      const res = await fetch(url);
      outer: {
        for (let i = 0; i < 2; i++) {
          if (flag) break outer;
        }
      }
      return await res.json();
    }`),
    valid("unconditional IIFE settling response", `async function f(url: string) {
      const res = await fetch(url);
      await (async () => {
        await res.body?.cancel();
      })();
      return res.status;
    }`),
    valid("same-file wrapper that already cancels body before returning Response", `async function probeEndpoint(url: string): Promise<Response> {
      const res = await fetch(url);
      await res.body?.cancel();
      return res;
    }
    export async function isUp(url: string): Promise<boolean> {
      const res = await probeEndpoint(url);
      return res.ok;
    }`),
    valid("export const alias of response and response body hands off ownership", `const res1 = await fetch("https://example.com/a");
    export const exportedRes = res1;
    const res2 = await fetch("https://example.com/b");
    export const exportedBody = res2.body;`),
    valid("export specifier and default export hand off ownership", `const res1 = await fetch("https://example.com/a");
    export { res1 };
    const res2 = await fetch("https://example.com/b");
    export default res2;`),
    valid("labeled continue inside response declScope settles response after loop", `export async function f(url: string, matrix: readonly (readonly string[])[]) {
      const res = await fetch(url);
      outer: for (const row of matrix) {
        for (const cell of row) {
          if (cell === "skip") continue outer;
        }
      }
      return await res.json();
    }`),
    valid("same-file wrapper cancelling body inside try/catch before returning Response", `async function probeStatus(url: string): Promise<Response> {
      const res = await fetch(url);
      try {
        await res.body?.cancel();
      } catch {
        // ignore cancel error
      }
      return res;
    }
    export async function isHealthy(url: string): Promise<boolean> {
      const res = await probeStatus(url);
      return res.ok;
    }`),
    valid("same-file wrapper cancelling body under locked guard before returning Response", `async function drainResponse(url: string): Promise<Response> {
      const res = await fetch(url);
      if (res.body && !res.body.locked) {
        await res.body.cancel();
      }
      return res;
    }
    export async function checkEndpoint(url: string): Promise<number> {
      const res = await drainResponse(url);
      return res.status;
    }`),
    valid("pass-through browser wrapper called with relative URL outside server modules", `async function apiFetch(path: string, init?: RequestInit): Promise<Response> {
      return fetch(path, init);
    }
    export async function loadItems() {
      const res = await apiFetch("/api/items");
      if (!res.ok) throw new Error("failed");
      return await res.json();
    }`, "src/clients/items.ts"),
  ],
  invalid: [
    invalid("early return on !res.ok", `async function f(url: string) {
      const res = await fetch(url);
      if (!res.ok) return null;
      return await res.json();
    }`),
    invalid("early throw on 401", `async function f(url: string) {
      const res = await fetch(url);
      if (res.status === 401) throw new Error("unauthorized");
      return await res.json();
    }`),
    invalid("early return on 429", `async function f(url: string) {
      const res = await fetch(url);
      if (res.status === 429) {
        console.warn("rate limited");
        return null;
      }
      return await res.json();
    }`),
    invalid("switch branch throws without cancel", `async function f(url: string) {
      const res = await fetch(url);
      switch (res.status) {
        case 204:
          return null;
        case 401:
          throw new Error("auth");
        default:
          return await res.json();
      }
    }`),
    invalid("fallthrough after reading only status", `async function f(url: string) {
      const res = await fetch(url);
      if (!res.ok) console.warn("failed", res.status);
    }`),
    invalid("reading only redirect location header", `async function f(url: string) {
      const res = await fetch(url, { redirect: "manual" });
      return res.headers.get("location");
    }`),
    invalid("overwritten let response without cancelling first", `async function f(u1: string, u2: string) {
      let res = await fetch(u1);
      if (res.status === 401) {
        res = await fetch(u2);
      }
      return await res.json();
    }`),
    invalid("retry loop fallthrough leaks response", `async function f(url: string) {
      for (let i = 0; i < 3; i++) {
        const res = await fetch(url);
        if (res.ok) return await res.json();
      }
      return null;
    }`),
    invalid("retry loop continue leaks response", `async function f(url: string) {
      for (let i = 0; i < 3; i++) {
        const res = await fetch(url);
        if (res.status === 429) continue;
        return await res.json();
      }
      return null;
    }`),
    invalid("catch(() => null) still leaks on !res.ok", `async function f(url: string) {
      const res = await fetch(url).catch(() => null);
      if (!res) return null;
      if (!res.ok) return null;
      return await res.json();
    }`),
    invalid("ternary false branch leaks", `async function f(url: string) {
      const res = await fetch(url);
      return res.ok ? await res.json() : null;
    }`),
    invalid("204 OR 404 branch still leaks 404", `async function f(url: string) {
      const res = await fetch(url);
      if (res.status === 204 || res.status === 404) return null;
      return await res.json();
    }`),
    invalid("relative URL in Next route handler", `export async function GET() {
      const res = await fetch("/internal/health");
      if (!res.ok) return new Response("bad", { status: 502 });
      return new Response(await res.text());
    }`, "app/api/health/route.ts"),
    invalid("relative URL with server import", `import { Hono } from "hono";
    async function f() {
      const res = await fetch("/internal/health");
      if (!res.ok) return null;
      return await res.text();
    }`, "src/lib/proxy.ts"),
    invalid("relative URL with Authorization header", `async function f(token: string) {
      const res = await fetch("/internal/health", { headers: { Authorization: \`Bearer \${token}\` } });
      if (!res.ok) return null;
      return await res.text();
    }`, "src/lib/proxy.ts"),
    invalid("destructured metadata only", `async function f(url: string) {
      const res = await fetch(url);
      const { ok, status } = res;
      if (!ok) throw new Error(String(status));
      return await res.json();
    }`),
    invalid("local alias still leaks on early return", `async function f(url: string) {
      const res = await fetch(url);
      const r = res;
      if (!r.ok) return null;
      return await r.json();
    }`),
    invalid("try throws and catch returns without cancel", `async function f(url: string) {
      const res = await fetch(url);
      try {
        if (!res.ok) throw new Error("bad");
        return await res.json();
      } catch {
        return null;
      }
    }`),
    invalid("globalThis.fetch early return", `async function f(url: string) {
      const res = await globalThis.fetch(url);
      if (!res.ok) return null;
      return await res.json();
    }`),
    invalid("deep doubling spread init chain without HEAD reports fast", `async function f(url: string) {
      ${spreadChain('{ method: "GET" }')}
      const res = await fetch(url, o60);
      if (!res.ok) return null;
      return await res.json();
    }`),
    invalid("logical-and res && res.ok is not a handoff", `async function f(url: string) {
      const res = await fetch(url);
      const ok = res && res.ok;
      if (!ok) return null;
      return await res.json();
    }`),
    invalid("local closure declaration does not settle before early return", `async function f(url: string) {
      const res = await fetch(url);
      const read = () => res.json();
      if (!res.ok) return null;
      return await read();
    }`),
    invalid("console.error(res) is not a handoff", `async function f(url: string) {
      const res = await fetch(url);
      if (!res.ok) {
        console.error("failed", res);
        return null;
      }
      return await res.json();
    }`),
    invalid("res.clone() leaves original body unconsumed", `async function f(url: string) {
      const res = await fetch(url);
      return res.clone();
    }`),
    invalid("direct ObjectPattern destructuring metadata only", `async function f(url: string) {
      const { ok, status } = await fetch(url);
      if (!ok) return status;
      return 200;
    }`),
    invalid("short-circuit nullish assignment does not always settle", `async function f(url: string, cached: string | null) {
      const res = await fetch(url);
      let out = cached;
      out ??= await res.text();
      return out;
    }`),
    invalid("unknown property read res.cf does not settle", `async function f(url: string) {
      const res = await fetch(url);
      const cf = (res as { cf?: unknown }).cf;
      if (!res.ok) return null;
      void cf;
      return await res.json();
    }`),
    invalid("unbound metadata-only (await fetch(url)).ok", `async function f(url: string) {
      return (await fetch(url)).ok;
    }`),
    invalid("Worker service binding env.SERVICE.fetch leak", `async function f(env: { SERVICE: { fetch(u: string): Promise<Response> } }, url: string) {
      const res = await env.SERVICE.fetch(url);
      if (!res.ok) return null;
      return await res.json();
    }`),
    invalid("Durable Object stub.fetch leak", `async function f(stub: { fetch(u: string): Promise<Response> }) {
      const r = await stub.fetch("https://do/receive");
      if (r.status >= 500) throw new Error("failed");
    }`),
    invalid("server-only file inside apps/web still reports", `import "server-only";
    async function f(url: string) {
      const res = await fetch(url);
      if (!res.ok) return null;
      return await res.json();
    }`, "products/app/apps/web/src/clients/icon.ts"),
    invalid("Durable Object env.MY_DO.get(id).fetch leak", `async function f(env: { MY_DO: { get(id: string): { fetch(u: string): Promise<Response> } } }, id: string) {
      const res = await env.MY_DO.get(id).fetch("https://do/ping");
      if (!res.ok) return null;
      return await res.json();
    }`),
    invalid("loop break with const res declared inside loop leaks", `async function f(url: string) {
      for (let i = 0; i < 3; i++) {
        const res = await fetch(url);
        if (res.ok) break;
        await res.body?.cancel();
      }
    }`),
    invalid("optional call parse?.(await res.text()) may skip consumption", `async function f(url: string, parse?: (t: string) => unknown) {
      const res = await fetch(url);
      return parse?.(await res.text());
    }`),
    invalid("concise arrow function unbound metadata-only (await fetch(url)).ok", `export const isHealthy = async (url: string) => (await fetch(url)).ok;`),
    invalid("new.target.env is not mistaken for Vite import.meta.env", `export class Runner {
      constructor() { void (new.target as { env?: unknown }).env; }
      async check(url: string) {
        const res = await fetch(url);
        if (!res.ok) return null;
        return await res.json();
      }
    }`),
    invalid("top-level await fetch without body consumption", `import process from "node:process";
    const res = await fetch("https://example.com/health");
    process.exitCode = res.ok ? 0 : 1;`),
    invalid("same-file fetch wrapper helper caller leaks on error", `async function timedFetch(url: string): Promise<Response> {
      return fetch(url, { signal: AbortSignal.timeout(5000) });
    }
    export async function load(url: string) {
      const res = await timedFetch(url);
      if (!res.ok) return null;
      return await res.json();
    }`),
    invalid("recursive same-file fetch wrapper helper caller leaks on error", `async function fetchWithRedirect(url: string, left = 3): Promise<Response> {
      const res = await fetch(url, { redirect: "manual" });
      const loc = res.status >= 300 && res.status < 400 ? res.headers.get("location") : null;
      if (!loc) return res;
      await res.body?.cancel();
      if (left === 0) throw new Error("too many redirects");
      return fetchWithRedirect(loc, left - 1);
    }
    export async function load(url: string) {
      const res = await fetchWithRedirect(url);
      if (!res.ok) throw new Error("failed");
      return await res.arrayBuffer();
    }`),
    {
      name: "Promise.all array destructuring leaks both responses on early return",
      code: `async function f(u1: string, u2: string) {
        const [r1, r2] = await Promise.all([fetch(u1), fetch(u2)]);
        if (!r1.ok || !r2.ok) return null;
        return [await r1.json(), await r2.json()];
      }`,
      filename: "src/server/client.ts",
      errors: [{ messageId: "unconsumed" as const }, { messageId: "unconsumed" as const }],
    },
    invalid("fetch with finally chain leaks on early return", `async function f(url: string) {
      const res = await fetch(url).finally(() => undefined);
      if (!res.ok) return null;
      return await res.json();
    }`),
    invalid("conditional cancel inside finally does not unconditionally settle", `async function f(url: string, debug: boolean) {
      const res = await fetch(url);
      try {
        return res.status;
      } finally {
        if (debug) await res.body?.cancel();
      }
    }`),
    invalid("optional member call parser?.parse(await res.text()) may skip consumption", `async function f(url: string, parser?: { parse(s: string): unknown }) {
      const res = await fetch(url);
      return parser?.parse(await res.text());
    }`),
    invalid("destructuring assignment default does not unconditionally settle", `async function f(url: string, obj: { x?: string }) {
      const res = await fetch(url);
      let x: string;
      ({ x = await res.text() } = obj);
      return x;
    }`),
    invalid("labeled break out of block leaks response", `async function f(url: string) {
      outer: {
        const res = await fetch(url);
        for (let i = 0; i < 1; i++) {
          if (!res.ok) break outer;
        }
        return await res.json();
      }
      return null;
    }`),
    invalid("labeled continue to outer loop leaks response", `async function f(urls: readonly string[]) {
      outer: for (const u of urls) {
        const res = await fetch(u);
        for (let j = 0; j < 2; j++) {
          if (!res.ok) continue outer;
        }
        return await res.json();
      }
      return null;
    }`),
    invalid("fake no-body collection name with non-empty status codes still reports", `const EMPTY_BODY = [404, 500];
    async function f(url: string) {
      const res = await fetch(url);
      if (EMPTY_BODY.includes(res.status)) return null;
      return await res.json();
    }`),
    invalid("explicit server file with DOM check still reports", `import "server-only";
    export async function f(url: string) {
      if (typeof window !== "undefined") throw new Error("server only");
      const res = await fetch(url);
      if (!res.ok) return null;
      return await res.json();
    }`, "src/lib/server-check.ts"),
    invalid("explicit server file does not skip credentials include or keepalive", `import "server-only";
    export async function f(url: string) {
      const res = await fetch(url, { credentials: "include", keepalive: true });
      if (!res.ok) return null;
      return await res.json();
    }`, "src/lib/server-creds.ts"),
    invalid("HEAD method overridden by trailing unknown spread still reports", `async function f(url: string, extra: RequestInit) {
      const res = await fetch(url, { method: "HEAD", ...extra });
      return res.status;
    }`),
    invalid("uninstantiated class field does not settle response", `async function f(url: string) {
      const res = await fetch(url);
      const C = class {
        body = res.text();
      };
      void C;
      return res.status;
    }`),
    invalid("conditional IIFE does not unconditionally settle response", `async function f(url: string, flag: boolean) {
      const res = await fetch(url);
      (() => {
        if (flag) return res.json();
      })();
      return res.status;
    }`),
    invalid("module-scoped settled flag does not silence conditional finally leak", `let moduleConsumed = false;
    export async function f(url: string) {
      const res = await fetch(url);
      try {
        if (!res.ok) return null;
        const data = await res.json();
        moduleConsumed = true;
        return data;
      } finally {
        if (!moduleConsumed) await res.body?.cancel();
      }
    }`),
    invalid("loop-outer settled flag does not silence conditional finally leak", `export async function f(urls: readonly string[]) {
      let consumed = false;
      for (const url of urls) {
        const res = await fetch(url);
        try {
          if (!res.ok) continue;
          await res.json();
          consumed = true;
        } finally {
          if (!consumed) await res.body?.cancel();
        }
      }
    }`),
    invalid("same-file wrapper called with relative path still reports when inner fetch uses absolute base", `const API_BASE = "https://api.example.com";
    async function apiFetch(path: string, init?: RequestInit) {
      return fetch(\`\${API_BASE}\${path}\`, init);
    }
    export async function load() {
      const res = await apiFetch("/users");
      if (!res.ok) return null;
      return await res.json();
    }`, "src/clients/api.ts"),
    invalid("class static block with conditional read does not settle response", `export async function f(url: string, flag: boolean) {
      const res = await fetch(url);
      const C = class {
        static {
          if (flag) void res.text();
        }
      };
      void C;
      return res.status;
    }`),
    invalid("same-file wrapper returning same response var in both ternary branches still reports", `async function wrapperReuseVar(url: string, flag: boolean) {
      const res = await fetch(url);
      return flag ? res : res;
    }
    export async function f(url: string, flag: boolean) {
      const res = await wrapperReuseVar(url, flag);
      if (!res.ok) return null;
      return await res.json();
    }`),
    invalid("let EMPTY_BODY with non-empty statuses is not treated as no-body collection", `let EMPTY_BODY = [404, 500];
    export async function f(url: string) {
      const res = await fetch(url);
      if (EMPTY_BODY.includes(res.status)) return null;
      return await res.json();
    }`),
    {
      name: "globalThis.Promise.all array destructuring leaks both responses",
      code: `export async function f(u1: string, u2: string) {
        const [r1, r2] = await globalThis.Promise.all([fetch(u1), fetch(u2)]);
        if (!r1.ok || !r2.ok) return null;
        return [await r1.json(), await r2.json()];
      }`,
      filename: "src/server/client.ts",
      errors: [{ messageId: "unconsumed" as const }, { messageId: "unconsumed" as const }],
    },
    invalid("same-file wrapper with conditional cancel still leaves caller response unsettled", `async function maybeDrain(url: string, cond: boolean): Promise<Response> {
      const res = await fetch(url);
      if (cond) await res.body?.cancel();
      return res;
    }
    export async function check(url: string, cond: boolean): Promise<number> {
      const res = await maybeDrain(url, cond);
      return res.status;
    }`),
  ],
});
