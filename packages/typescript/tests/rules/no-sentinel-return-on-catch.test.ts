// vitest: shared-module-graph
import { spawnSync } from "node:child_process";
import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

import { expect, it } from "vitest";

import rule from "../../src/rules/no-sentinel-return-on-catch.js";
import { ruleTester } from "./_tester.js";

const RULE_TESTER = ruleTester();

const FAILED_READS: readonly (readonly [name: string, code: string])[] = [
  ["conditional", "export async function getRoomKv<T>(room: string, key: string): Promise<null | T> { try { const db = getDB(); const row = await db.prepare(`SELECT value FROM room_kv WHERE room = ? AND key = ?`).bind(room, key).first<{ value: null | string }>(); return row?.value ? (JSON.parse(row.value) as T) : null; } catch { return null; } }"],
  ["the row itself", "async function getCustomer(id) { if (!id || !hasDB()) return null; try { return await getDB().prepare(`SELECT id, phone FROM customers WHERE id = ?`).bind(id).first(); } catch { return null; } }"],
  ["guard", "async function screen(db, room) { try { const row = await db.prepare(`SELECT screen FROM screen_state WHERE room = ?`).bind(room).first(); if (!row) return null; return toScreen(row); } catch { return null; } }"],
  ["number", "async function lastSeqNow(room: string): Promise<number> { if (!hasDB()) return 0; try { const row = await getDB().prepare(`SELECT COALESCE(MAX(seq), 0) AS m FROM live_events WHERE room = ?`).bind(room).first<{ m: number }>(); return row?.m ?? 0; } catch { return 0; } }"],
  ["object", "async function readVerified(id) { try { const row = await getDB().prepare(`SELECT customer, phone FROM voice_sessions WHERE id = ?`).bind(id).first(); return { customer: row?.customer ?? null, phone: row?.phone ?? null }; } catch { return { customer: null, phone: null }; } }"],
  ["name of a private method", "class Store { async #paidAt(db, id) { try { const row = await db.prepare(`SELECT paid_at FROM loans WHERE id = ?`).bind(id).first(); return row?.paid_at ?? null; } catch { return null; } } }"],
  ["no answer after an unfollowed statement", "async function paidAt(db, id) { try { const row = await db.prepare(`SELECT paid_at FROM loans WHERE id = ?`).bind(id).first(); while (tries < 3) { tries += 1; } return row?.paid_at ?? null; } catch { return null; } }"],
  ["quoted table", "async function paidAt(db, id) { try { const row = await db.prepare(`SELECT paid_at FROM \"loans\" WHERE id = ?`).bind(id).first(); return row?.paid_at ?? null; } catch { return null; } }"],
  ["object with a list", "async function loadSession(id) { try { const row = await getDB().prepare(`SELECT history FROM chat_sessions WHERE id = ?`).bind(id).first(); if (!row) return { name: '', history: [] }; return { name: row.name, history: parseHistory(row.history) }; } catch { return { name: '', history: [] }; } }"],
  ["count of a list", "async function room(db, since) { try { const { results } = await db.prepare(`SELECT DISTINCT room FROM call_logs WHERE started_at > ?`).bind(since).all(); if (results.length === 1) return normalize(results[0].room); return null; } catch { return null; } }"],
  ["parsed list", "async function room(db) { try { const { results } = await db.prepare(`SELECT room FROM call_logs`).all(); const rooms = rowsOf(RoomSchema, results); const [only] = rooms; return rooms.length === 1 && only !== undefined ? normalize(only.room) : null; } catch { return null; } }"],
  ["tagged query", "async function lastTickFailure() { try { const row = parseRows(FailureSchema, await sql`SELECT created_at FROM ops_events WHERE kind = ${KIND} LIMIT 1`).at(0); if (row === undefined) return null; return { at: row.created_at }; } catch { return null; } }"],
  ["gateway that takes a schema", "class Store { #sql; async knownCallRoom(callId) { try { const app = await this.#sql.first(RoomSchema, 'SELECT room FROM call_logs WHERE call_id = ?', callId); return app?.room === null || app?.room === undefined ? null : { room: app.room }; } catch { return null; } } }"],
  ["return after the try", "async function findOrder(query) { let exact; let rest; try { const db = getDB(); exact = await db.prepare(`SELECT id FROM orders WHERE id = ?`).bind(query).first(); if (exact) { rest = []; } else { const listed = await db.prepare(`SELECT id FROM orders`).all(); rest = listed.results; } } catch { return null; } if (exact) return readOrder(exact); const hit = rest.find((row) => idEq(query, row.id)); return hit ? readOrder(hit) : null; }"],
  ["query in a constant", "const QUERY = 'SELECT id FROM tenants ' + 'WHERE id = ?'; async function tenant(db, id) { try { const statement = db.prepare(QUERY).bind(id); const row = await statement.first(); return row?.id ?? null; } catch { return null; } }"],
  ["zero for a count", "async function load(db, id) { if (!id) return 0; try { const row = await db.prepare(`SELECT COUNT(*) AS n FROM messages`).first(); return row?.n ?? 0; } catch { return 0; } }"],
  ["maximum of nothing", "async function load(db, id) { if (!id) return null; try { const row = await db.prepare(`SELECT MAX(at) AS last FROM visits`).first(); return row?.last ?? null; } catch { return null; } }"],
  ["maximum of each group", "async function load(db, id) { if (!id) return null; try { const row = await db.prepare(`SELECT MAX(at) AS last FROM visits GROUP BY user_id`).first(); return row?.last ?? null; } catch { return null; } }"],
  ["comment behind the function", "async function load(db, id) { try { const row = await db.prepare(`SELECT v FROM tenants WHERE id = ?`).bind(id).first(); return row?.v ?? null; } catch { return null; }\n // later\n }"],
  ["function that writes later", "async function load(db, id) { try { const save = async () => { await store(id); }; const row = await db.prepare(`SELECT v FROM tenants WHERE id = ?`).bind(id).first(); return row?.v ?? null; } catch { return null; } }"],
  ["directive for another rule", "async function tenant(db, id) { try { const row = await db.prepare(`SELECT id FROM tenants WHERE id = ?`).bind(id).first(); return row ?? null; } catch { // eslint-disable-next-line no-restricted-syntax -- shared style\n return null; } }"],
];

RULE_TESTER.run("no-sentinel-return-on-catch", rule, {
  valid: [
    {
      name: "accepts undefined beside the data of a safe parse",
      code: "async function read(url) { try { const reply = await fetch(url); return Reply.safeParse(await reply.json()).data; } catch { return undefined; } }",
    },
    {
      name: "accepts undefined beside the data of a stored safe parse",
      code: "async function read(url) { try { const reply = await fetch(url); const parsed = Reply.safeParse(await reply.json()); count(url); return parsed.data; } catch { return undefined; } }",
    },
    {
      name: "accepts undefined beside the data of an awaited safe parse",
      code: "async function read(url) { try { const reply = await fetch(url); return (await Reply.safeParseAsync(await reply.json())).data; } catch { return undefined; } }",
    },
    {
      name: "recognizes a static computed logger before returning a fallback",
      code: "function load() { try { return read(); } catch (error) { console['error'](error); return null; } }",
    },
    {
      name: "recognizes a static computed error reporter before returning a fallback",
      code: "function load() { try { return read(); } catch (error) { telemetry['captureException'](error); return null; } }",
    },

    { name: "preserves injected fallback named undefined", code: "function run(undefined) { try { return load(); } catch { return undefined; } }" },
    { name: "preserves wrapped lexical fallback named undefined", code: "const undefined = fallback; function run() { try { return load(); } catch { return undefined as Value; } }" },
    { name: "accepts the documented reported fallback", code: "function load() { try { return read(); } catch (error) { logger.warn('load failed', error); return null; } }" },
    {
      name: "ignores generated request clients",
      code: "async function request() { try { return await run(); } catch { return undefined; } }",
      filename: "/repo/src/openapi-gen/requests/core/request.ts",
    },
    {
      name: "allows an unannotated predicate named with an Exists suffix",
      code: "async function directoryExists(p) { try { const s = await stat(p); return s.isDirectory(); } catch { return false; } }",
    },
    {
      name: "allows an unannotated predicate named with an is prefix",
      code: "function isClientReference(x) { try { return x.$$typeof === SYM; } catch { return false; } }",
    },
    {
      name: "allows an unannotated predicate assigned to a variable",
      code: "const hasDependency = ({ name }) => { try { return Boolean(require.resolve(name)); } catch { return false; } };",
    },
    {
      name: "allows the same sentinel on a normal ternary path",
      code: "function verify(value, valid) { try { return valid ? value : false; } catch { return false; } }",
    },
    {
      name: "allows null on both a normal ternary path and the catch path",
      code: "function readVersion(content) { try { const p = parse(content); return typeof p.version === 'string' ? p.version : null; } catch { return null; } }",
    },
    {
      name: "allows the same sentinel on a nullish-coalescing path",
      code: "function lookup(id) { try { return cache.get(id) ?? null; } catch { return null; } }",
    },
    {
      name: "allows the same sentinel on an or-fallback path",
      code: "function enabled(config) { try { return config.enabled || false; } catch { return false; } }",
    },
    {
      name: "allows undefined when optional chaining models ordinary absence",
      code: "function readTitle(config) { try { return config.current?.title; } catch { return undefined; } }",
    },
    {
      name: "leaves promise catch handlers to no-silent-promise-catch",
      code: "async function load() { return request().catch(() => []); }",
    },

    {
      code: `
        function f() {
          try { return run(); }
          catch (e) { throw e; }
        }
      `,
    },

    {
      code: `
        function f() {
          try { return run(); }
          catch (e) { throw new Error("wrapped", { cause: e }); }
        }
      `,
    },

    {
      code: `
        function f() {
          try { return run(); }
          catch (e) {
            if (isFatal(e)) throw e;
            return null;
          }
        }
      `,
    },

    {
      code: `
        function f() {
          try { return run(); }
          catch (e) { return fallback(e); }
        }
      `,
    },

    {
      code: `
        function f() {
          try { return run(); }
          catch (e) {
            const result = recover(e);
            return result;
          }
        }
      `,
    },

    {
      code: `
        function f() {
          try { return run(); }
          catch (e) { return defaults.value; }
        }
      `,
    },

    {
      code: `
        function f() {
          try { return run(); }
          catch (e) { return [fallbackItem]; }
        }
      `,
    },

    {
      code: `
        function f() {
          try { return run(); }
          catch (e) { return { ok: false, error: e }; }
        }
      `,
    },

    {
      code: `
        function f() {
          try { return run(); }
          catch (e) { return 0; }
        }
      `,
    },

    {
      code: `
        function f() {
          try { return run(); }
          catch (e) { return ""; }
        }
      `,
    },

    {
      code: `
        function f() {
          try { run(); }
          catch (e) { return; }
        }
      `,
    },

    {
      code: `
        function f() {
          try { return run(); }
          catch (e) {
            if (cond) return null;
            return recover(e);
          }
        }
      `,
    },

    {
      code: `
        function f() {
          try { run(); }
          catch (e) {}
        }
      `,
    },

    {
      code: `
        function f() {
          try { return run(); }
          catch (e) {
            log(e);
            throw e;
          }
        }
      `,
    },

    {
      code: `
        function fetchRows() {
          try { return query(); }
          catch (e) {
            console.error("query failed", e);
            return [];
          }
        }
      `,
    },

    {
      code: `
        function lookup(id) {
          try { return store.get(id); }
          catch (err) {
            onUnexpectedError(err);
            return undefined;
          }
        }
      `,
    },

    {
      code: `
        function load() {
          try { return read(); }
          catch (e) {
            logger.warn("load failed", e);
            return null;
          }
        }
      `,
    },
    {
      name: "allows JSON.parse as a safe-parse contract",
      code: `
        function safeParse(x) {
          try { return JSON.parse(x); }
          catch { return undefined; }
        }
      `,
    },
    {
      name: "allows a safe parse after earlier work in the try body",
      code: `
        function readConfig(text) {
          try {
            let parsed;
            parsed = JSON.parse(text);
            return parsed;
          } catch { return null; }
        }
      `,
    },
    {
      name: "allows pure array validation after JSON parsing",
      code: `
        function parseMessages(text) {
          try {
            const parsed = JSON.parse(text);
            return Array.isArray(parsed) ? parsed : [];
          } catch { return []; }
        }
      `,
    },
    {
      name: "allows optional browser-storage reads around JSON parsing",
      code: `
        function readRecent() {
          try {
            const parsed = JSON.parse(window.localStorage.getItem('recent') ?? '[]');
            return Array.isArray(parsed) ? parsed : [];
          } catch { return []; }
        }
      `,
    },
    {
      name: "allows a deliberate Error throw used only to capture and inspect its stack",
      code: `
        function inferMarker() {
          try { throw Error(); }
          catch (error) {
            const stack = error.stack;
            inspect(stack);
            return null;
          }
        }
      `,
    },

    {
      code: `
        function compile(pattern) {
          try { return new RegExp(pattern); }
          catch { return null; }
        }
      `,
    },

    {
      code: `
        function hasFeature(name) {
          if (!name) return false;
          try { return registry.check(name); }
          catch { return false; }
        }
      `,
    },
    {
      name: "allows reporting a caught error nested in structured metadata",
      code: `
        async function scan(repo) {
          try { return await github.listOpenPullRequests(repo); }
          catch (err) {
            logEvent('pr_scan.list_failed', { repo, error: err instanceof Error ? err.message : String(err) });
            return null;
          }
        }
      `,
    },
    {
      name: "allows a configured free logging function",
      code: `
        async function scan(repo) {
          try { return await github.listOpenPullRequests(repo); }
          catch (err) {
            emit('pr_scan.list_failed', { repo, cause: String(err) });
            return null;
          }
        }
      `,
      options: [{ logFunctions: ["emit"] }],
    },
    {
      name: "allows a configured logger receiver",
      code: `
        function load() {
          try { return read(); }
          catch (e) { obs.warn("load failed", e); return null; }
        }
      `,
      options: [{ loggerNames: ["obs"] }],
    },
    {
      name: "allows an explicit failure log when a bare catch has no binding",
      code: `
        function load() {
          try { return read(); }
          catch { logger.warn("load failed"); return null; }
        }
      `,
    },
    {
      name: "allows a safe constructor nested in a returned comparison",
      code: `
        function isHttpsUrl(s: string): boolean {
          try { return new URL(s).protocol === 'https:'; }
          catch { return false; }
        }
      `,
    },
    {
      name: "allows a sole awaited body decoder",
      code: `
        async function readBody(request) {
          try { return await request.json(); }
          catch { return null; }
        }
      `,
    },
    {
      name: "allows a declared boolean predicate",
      code: `
        function canReach(host: string): boolean {
          try { return probe(host); }
          catch { return false; }
        }
      `,
    },
    {
      name: "allows a cast sentinel in a declared boolean predicate",
      code: "function isReady(): boolean { try { return probe(); } catch { return false as boolean; } }",
    },
    {
      name: "does not treat a non-null assertion as a sentinel",
      code: "function load() { try { return read(); } catch { return cached!; } }",
    },
    {
      name: "allows a declared asynchronous boolean predicate",
      code: `
        async function canReach(host: string): Promise<boolean> {
          try { return await probe(host); }
          catch { return false; }
        }
      `,
    },
    {
      name: "allows a reason in the catch of a SQL read",
      code: "async function loggedStart(db, callId) { try { const row = await db.prepare(`SELECT started_at FROM call_logs WHERE call_id = ?`).bind(callId).first(); return row?.started_at ?? null; } catch { // no call_logs table yet: the payload's own start time decides\n return null; } }",
    },
    {
      name: "allows a logged failure of a SQL read",
      code: "async function lastSeq(db) { try { const row = await db.prepare(`SELECT MAX(seq) AS m FROM live_events`).first(); return row?.m ?? 0; } catch (error) { console.error('lastSeq failed', error); return 0; } }",
    },
    {
      name: "allows a catch that inspects the error of a SQL read",
      code: "async function find(db, id) { try { const row = await db.prepare(`SELECT name FROM customers WHERE id = ?`).bind(id).first(); return row?.name ?? null; } catch (error) { if (!isMissingTable(error)) throw error; return null; } }",
    },
    {
      name: "allows null for a write that was not saved",
      code: "async function save(db, id) { try { const row = await db.prepare(`INSERT INTO tickets (id) VALUES (?) RETURNING id`).bind(id).first(); return row?.id ?? null; } catch { return null; } }",
    },
    {
      name: "allows null when the try reads and writes",
      code: "async function take(db, id) { try { const row = await db.prepare(`SELECT status FROM jobs WHERE id = ?`).bind(id).first(); if (!row) return null; await db.prepare(`UPDATE jobs SET status = 'taken' WHERE id = ?`).bind(id).run(); return row; } catch { return null; } }",
    },
    {
      name: "allows null when the try also awaits work that may write",
      code: "async function take(db, id) { try { const row = await db.prepare(`SELECT status FROM jobs WHERE id = ?`).bind(id).first(); if (!row) return null; await openTicket(row); return row; } catch { return null; } }",
    },
    {
      name: "allows null for a query without a table",
      code: "async function trivialQuery() { try { return parseRows(OneRowSchema, await sql`SELECT 1 AS one`).at(0)?.one ?? null; } catch { return null; } }",
    },
    {
      name: "allows null in a named probe",
      code: "async function databaseHealth(db) { try { const row = await db.prepare(`SELECT id FROM tenants LIMIT 1`).first(); return row?.id ?? null; } catch { return null; } }",
    },
    {
      name: "allows version zero before the first migration",
      code: "async function storedVersion(db) { try { const row = await db.prepare(`SELECT version FROM schema_meta WHERE id = 1`).first(); return row?.version ?? 0; } catch { return 0; } }",
    },
    {
      name: "allows a failed SQL read that differs from a missing row",
      code: "async function balance(db, id) { try { const row = await db.prepare(`SELECT amount FROM accounts WHERE id = ?`).bind(id).first(); if (row?.closed) return null; return row ? row.amount : undefined; } catch { return null; } } async function count(db) { try { const { results } = await db.prepare(`SELECT id FROM accounts`).all(); return results.length === 0 ? -1 : results.length; } catch { return 0; } }",
    },
    {
      name: "allows a failed SQL read in object form that differs from a missing row",
      code: "async function verified(db, id) { try { const row = await db.prepare(`SELECT phone FROM sessions WHERE id = ?`).bind(id).first(); return { phone: row?.phone ?? null, isKnown: true }; } catch { return { phone: null, isKnown: false }; } }",
    },
    {
      name: "allows null when only an early exit without a read returns it",
      code: "async function rows(db, id) { if (!id) return null; try { const { results } = await db.prepare(`SELECT id FROM calls WHERE room = ?`).bind(id).all(); return results; } catch { return null; } }",
    },
    {
      name: "allows null when a missing row throws",
      code: "async function rows(db, id) { if (!id) return null; try { const row = await db.prepare(`SELECT id FROM calls WHERE room = ?`).bind(id).first(); if (!row) throw new NotFound(id); return row; } catch { return null; } }",
    },
    {
      name: "does not guess what an unknown test decides without a row",
      code: "async function pick(db) { try { const row = await db.prepare(`SELECT id FROM calls`).first(); if (allows(row)) return null; return describe(row); } catch { return null; } }",
    },
    {
      name: "does not follow a value that a loop may replace",
      code: "async function last(db, days) { if (!db) return null; try { let best = null; const row = await db.prepare(`SELECT id FROM calls`).first(); for (const day of days) best = day; return best; } catch { return null; } }",
    },
    {
      name: "does not follow an object that a helper fills",
      code: "async function load(db) { try { const { results } = await db.prepare(`SELECT id FROM calls`).all(); const state = { id: null }; state.id = pick(); return state; } catch { return { id: null }; } }",
    },
    {
      name: "allows null for a failed request",
      code: "async function quote(symbol) { try { const res = await fetch(`https://quotes.example/${symbol}`); if (!res.ok) return null; return await res.json(); } catch { return null; } }",
    },
    {
      name: "leaves a SQL read whose own handler answers the failure",
      code: "async function find(db, id) { try { const row = await db.prepare(`SELECT id FROM calls WHERE room = ?`).bind(id).first().catch(() => FAILED); if (!row) return null; return row; } catch { return null; } }",
    },
    {
      name: "leaves a failed list read that its own handler answers",
      code: "async function room(db) { try { const { results } = await db.prepare(`SELECT id FROM calls`).all().catch(() => ({ results: [] })); if (results.length === 0) return null; return results[0].id; } catch { return null; } }",
    },
    {
      name: "allows a catch that does something before it returns null",
      code: "async function room(db) { try { const row = await db.prepare(`SELECT id FROM calls`).first(); if (!row) return null; return row.id; } catch { failures.add(1); return null; } }",
    },
    {
      name: "allows null for a write inside a WITH query",
      code: "async function take(db) { try { const row = await db.prepare(`WITH taken AS (DELETE FROM jobs WHERE id = 1 RETURNING id) SELECT id FROM taken`).first(); if (!row) return null; return row.id; } catch { return null; } }",
    },
    {
      name: "does not follow a continue",
      code: "async function find(shards, room) { if (!room) return null; for (const db of shards) { try { const row = await db.prepare(\"SELECT id FROM calls WHERE room = ?\").bind(room).first(); if (!row) continue; return row; } catch { return null; } } return 'missing'; }",
    },
    {
      name: "does not follow a break",
      code: "async function find(shards, room) { if (!room) return null; for (const db of shards) { try { const row = await db.prepare(\"SELECT id FROM calls WHERE room = ?\").bind(room).first(); if (!row) break; return row; } catch { return null; } } return 'missing'; }",
    },
    {
      name: "does not follow a yield",
      code: "async function* find(db, room) { if (!room) return null; try { const row = await db.prepare(\"SELECT id FROM calls WHERE room = ?\").bind(room).first(); if (!row) yield 'missing'; return row; } catch { return null; } }",
    },
    {
      name: "allows state that tells failure from absence",
      code: "class Calls { async find(db, room) { if (!room) return null; this.state = 'failed'; try { const row = await db.prepare(\"SELECT id FROM calls WHERE room = ?\").bind(room).first(); this.state = row ? 'ready' : 'missing'; return row; } catch { return null; } } }",
    },
    {
      name: "allows a JSDoc contract that names the failure",
      code: "/** Null when none is set and also when the read fails: a call must never drop over a greeting. */\nexport async function find(db, room) { try { const row = await db.prepare(\"SELECT id FROM calls WHERE room = ?\").bind(room).first(); return row ?? null; } catch { return null; } }",
    },
    {
      name: "allows a JSDoc contract that names errors",
      code: "/** Database errors also give null: the caller then plays the default. */\nexport async function find(db, room) { try { const row = await db.prepare(\"SELECT id FROM calls WHERE room = ?\").bind(room).first(); return row ?? null; } catch { return null; } }",
    },
    {
      name: "allows a cache by its function name",
      code: "async function getCachedCall(db, room) { try { const row = await db.prepare(\"SELECT id FROM calls WHERE room = ?\").bind(room).first(); return row ?? null; } catch { return null; } }",
    },
    {
      name: "does not follow a try inside a loop",
      code: "async function firstOpen(db, rooms) { for (const room of rooms) { try { const row = await db.prepare(`SELECT id FROM calls WHERE room = ?`).bind(room).first(); if (row) return row.id; } catch { return null; } } return null; }",
    },
    {
      name: "does not guess what a predicate says about no rows",
      code: "async function open(db) { try { const { results } = await db.prepare(`SELECT id FROM calls`).all(); if (hasOpen(results)) return null; return results; } catch { return null; } }",
    },
    {
      name: "allows a default that an outage may use too",
      code: "const DEFAULTS = { language: 'ar' }; async function load(db, id) { try { const row = await db.prepare(\"SELECT language FROM settings WHERE id = ?\").bind(id).first(); return row ?? DEFAULTS; } catch { return DEFAULTS; } }",
    },
    {
      name: "allows an object with text that can name the failure",
      code: "async function load(db, id) { try { const row = await db.prepare(\"SELECT total FROM orders WHERE id = ?\").bind(id).first(); if (!row) return { ok: false, error: 'Could not load the order' }; return { ok: true, total: row.total }; } catch { return { ok: false, error: 'Could not load the order' }; } }",
    },
    {
      name: "allows an object with a number that can name the failure",
      code: "async function load(db, id) { try { const row = await db.prepare(\"SELECT total FROM orders WHERE id = ?\").bind(id).first(); if (!row) return { status: 503 }; return { status: 200 }; } catch { return { status: 503 }; } }",
    },
    {
      name: "allows an object that says true",
      code: "async function load(db, id) { try { const row = await db.prepare(\"SELECT total FROM orders WHERE id = ?\").bind(id).first(); if (!row) return { isClosed: true }; return { isClosed: false }; } catch { return { isClosed: true }; } }",
    },
    {
      name: "allows a wrapped predicate over a SQL read",
      code: "const isOpen = cache(async (db, id) => { try { const row = await db.prepare(\"SELECT open FROM branches WHERE id = ?\").bind(id).first(); if (!row) return false; return row.open === 1; } catch { return false; } });",
    },
    {
      name: "allows false, which a predicate may answer",
      code: "async function paid(db, id) { try { const row = await db.prepare(\"SELECT status FROM loans WHERE id = ?\").bind(id).first(); if (!row) return false; return row.status === 'paid'; } catch { return false; } }",
    },
    {
      name: "allows a wrapped probe",
      code: "const databaseHealth = cache(async (db, id) => { try { const row = await db.prepare(\"SELECT v FROM tenants WHERE id = ?\").bind(id).first(); return row?.v ?? null; } catch { return null; } });",
    },
    {
      name: "allows a probe in a private method",
      code: "class Store { async #health(db, id) { try { const row = await db.prepare(\"SELECT v FROM tenants WHERE id = ?\").bind(id).first(); return row?.v ?? null; } catch { return null; } } }",
    },
    {
      name: "allows a probe that is assigned",
      code: "exports.databaseHealth = async (db, id) => { try { const row = await db.prepare(\"SELECT v FROM tenants WHERE id = ?\").bind(id).first(); return row?.v ?? null; } catch { return null; } };",
    },
    {
      name: "allows a status probe",
      code: "async function databaseStatus(db, id) { try { const row = await db.prepare(\"SELECT v FROM tenants WHERE id = ?\").bind(id).first(); return { up: row !== null }; } catch { return { up: false }; } }",
    },
    {
      name: "allows the migrations of another schema",
      code: "async function load(db, id) { try { const row = await db.prepare(\"SELECT v FROM drizzle.__drizzle_migrations WHERE id = ?\").bind(id).first(); return row?.v ?? null; } catch { return null; } }",
    },
    {
      name: "allows quoted migrations",
      code: "async function load(db, id) { try { const row = await db.prepare(\"SELECT v FROM \\\"schema_migrations\\\" WHERE id = ?\").bind(id).first(); return row?.v ?? null; } catch { return null; } }",
    },
    {
      name: "allows a schema version among other values",
      code: "async function load(db) { try { const row = await db.prepare(\"SELECT v FROM meta WHERE key = 'schema_version'\").first(); return row?.v ?? 0; } catch { return 0; } }",
    },
    {
      name: "allows a cache that can't be read",
      code: "async function load(db, id) { try { const row = await db.prepare(\"SELECT v FROM translation_cache WHERE id = ?\").bind(id).first(); return row?.v ?? null; } catch { return null; } }",
    },
    {
      name: "allows a reason above the try",
      code: "async function load(db, id) { // A failed read is fine here: the next poll corrects it.\n try { const row = await db.prepare(\"SELECT v FROM messages WHERE id = ?\").bind(id).first(); return row?.v ?? null; } catch { return null; } }",
    },
    {
      name: "does not take prose for SQL",
      code: "async function name(model, text) { try { const name = await model.first(`Select the name from the first turn: ${text}`); return name ?? null; } catch { return null; } }",
    },
    {
      name: "allows a function in FROM, which may write",
      code: "async function load(db, id) { try { const row = await db.prepare(\"SELECT id FROM claim_next_job(1) WHERE id = ?\").bind(id).first(); return row ?? null; } catch { return null; } }",
    },
    {
      name: "allows a finally, which may report",
      code: "async function load(db, id) { let ok = false; try { const row = await db.prepare(\"SELECT v FROM tenants WHERE id = ?\").bind(id).first(); ok = true; return row?.v ?? null; } catch { return null; } finally { metrics.record(ok); } }",
    },
    {
      name: "does not follow a switch that may return",
      code: "async function load(db, id) { try { const row = await db.prepare(\"SELECT v FROM callers WHERE id = ?\").bind(id).first(); switch (id) { case 0: return 'unknown'; default: break; } return null; } catch { return null; } }",
    },
    {
      name: "does not follow an unknown test that may return",
      code: "async function load(db, id) { try { const row = await db.prepare(\"SELECT v FROM callers WHERE id = ?\").bind(id).first(); if (allows(id)) return UNKNOWN; return row ?? null; } catch { return null; } }",
    },
    {
      name: "does not follow a loop that may throw",
      code: "async function load(db, id) { try { const row = await db.prepare(\"SELECT v FROM callers WHERE id = ?\").bind(id).first(); for (const rule of rules) { if (!rule(row)) throw new Denied(); } return row ?? null; } catch { return null; } }",
    },
    {
      name: "does not follow an object given to a call",
      code: "async function load(db, id) { try { const row = await db.prepare(\"SELECT v FROM contacts WHERE id = ?\").bind(id).first(); const found = { name: null }; Object.assign(found, row ?? fallback); return found; } catch { return { name: null }; } }",
    },
    {
      name: "does not follow an object given to a nested call",
      code: "async function load(db, id) { try { const row = await db.prepare(\"SELECT v FROM contacts WHERE id = ?\").bind(id).first(); const found = { name: null }; if (!row) fill({ found }); return found; } catch { return { name: null }; } }",
    },
    {
      name: "does not follow a variable that a skipped branch writes",
      code: "async function load(db, id) { if (!id) return null; try { const row = await db.prepare(\"SELECT v FROM contacts WHERE id = ?\").bind(id).first(); let found = null; id && (found = pick()); return found; } catch { return null; } }",
    },
    {
      name: "does not guess what a helper makes of no rows",
      code: "async function load(db, pending) { try { const { results } = await db.prepare(\"SELECT id FROM orders\").all(); const all = mergeById(results, pending); return all.length === 0 ? null : all; } catch { return null; } }",
    },
    {
      name: "does not guess how a driver wraps its rows",
      code: "async function load(pool) { try { const [rows] = await pool.query(\"SELECT id FROM loans\"); return rows ?? null; } catch { return null; } }",
    },
    {
      name: "allows null when a missing row reads as something else",
      code: "async function load(db, id) { if (!id) return null; try { const row = await db.prepare(\"SELECT v FROM tenants WHERE id = ?\").bind(id).first(); return row?.v ?? 0; } catch { return null; } }",
    },
    {
      name: "ignores a SQL read in the catch",
      code: "async function load(db, id) { try { const row = await db.prepare(\"SELECT v FROM tenants WHERE id = ?\").bind(id).first(); return row?.v ?? null; } catch { return await db.prepare(\"SELECT v FROM old_tenants\").first(); } }",
    },
    {
      name: "leaves zero when the try reads nothing",
      code: "async function size(path) { try { const info = statSync(path); return 0; } catch { return 0; } }",
    },
    {
      name: "allows a private ping",
      code: "class Store { async #ping(db, id) { try { const row = await db.prepare(`SELECT v FROM tenants WHERE id = ?`).bind(id).first(); return row?.v ?? null; } catch { return null; } } }",
    },
    {
      name: "allows an object that says less without a row",
      code: "async function load(db, id) { try { const row = await db.prepare(`SELECT v FROM tenants WHERE id = ?`).bind(id).first(); return { v: row?.v ?? null }; } catch { return { v: null, isStale: null }; } }",
    },
    {
      name: "does not follow a try in a loop to its end",
      code: "async function load(db, ids) { if (!ids) return undefined; for (const id of ids) { try { const row = await db.prepare(`SELECT v FROM tenants WHERE id = ?`).bind(id).first(); if (row) return row; } catch { return undefined; } } return FALLBACK; }",
    },
    {
      name: "does not follow rows that another list replaces",
      code: "async function load(db, known) { try { const { results } = await db.prepare(`SELECT v FROM tenants`).all(); const rows = parseRows(Schema, known ?? results); return rows.length === 0 ? null : rows; } catch { return null; } }",
    },
    {
      name: "allows a missing row that ends in notFound",
      code: "async function load(db, id) { if (!id) return null; let row; try { row = await db.prepare(`SELECT v FROM tenants WHERE id = ?`).bind(id).first(); } catch { return null; } if (row === null) notFound(); return row; }",
    },
    {
      name: "allows a missing row that ends in a redirect",
      code: "async function load(db, id) { if (!id) return null; let row; try { row = await db.prepare(`SELECT v FROM tenants WHERE id = ?`).bind(id).first(); } catch { return null; } if (!row) { redirect('/new'); } return row; }",
    },
    {
      name: "allows a missing row that ends in a short-circuited call",
      code: "async function load(db, id) { if (!id) return null; let row; try { row = await db.prepare(`SELECT v FROM tenants WHERE id = ?`).bind(id).first(); } catch { return null; } row ?? notFound(); return row; }",
    },
    {
      name: "allows an invariant on the row",
      code: "async function load(db, id) { if (!id) return null; let row; try { row = await db.prepare(`SELECT v FROM tenants WHERE id = ?`).bind(id).first(); } catch { return null; } invariant(row, 'no such room'); return row; }",
    },
    {
      name: "allows a missing row that is created",
      code: "async function load(db, id) { if (!id) return null; let row; try { row = await db.prepare(`SELECT v FROM tenants WHERE id = ?`).bind(id).first(); } catch { return null; } if (row === null) await create(db, id); return row; }",
    },
    {
      name: "does not follow a call under an unknown test",
      code: "async function load(db, id) { if (!id) return null; let row; try { row = await db.prepare(`SELECT v FROM tenants WHERE id = ?`).bind(id).first(); } catch { return null; } if (id.isNew) register(id); return row; }",
    },
    {
      name: "does not follow a list that changes inside an object",
      code: "async function load(db, id) { try { const notes = []; const result = { notes }; const row = await db.prepare(`SELECT v FROM tenants WHERE id = ?`).bind(id).first(); if (row === null) notes.push('none'); return result; } catch { return { notes: null }; } }",
    },
    {
      name: "allows null for a count, which always has a row",
      code: "async function load(db, id) { if (!id) return null; try { const row = await db.prepare(`SELECT COUNT(*) AS n FROM messages`).first(); return row?.n ?? null; } catch { return null; } }",
    },
    {
      name: "allows null for EXISTS, which always has a row",
      code: "async function load(db, id) { if (!id) return null; try { const row = await db.prepare(`SELECT EXISTS (SELECT 1 FROM orders) AS found FROM users`).first(); return row?.found ?? null; } catch { return null; } }",
    },
    {
      name: "allows null for EXISTS without an outer FROM",
      code: "async function hasUser(db, id) { try { const row = await db.prepare(`SELECT EXISTS (SELECT 1 FROM users WHERE id = ?) AS ok`).bind(id).first(); return { row }; } catch { return { row: null }; } }",
    },
    {
      name: "allows null for scalar subqueries without an outer FROM",
      code: "async function countPair(db) { try { const row = await db.prepare(`SELECT (SELECT COUNT(*) FROM a) AS a, (SELECT COUNT(*) FROM b) AS b`).first(); return { row }; } catch { return { row: null }; } }",
    },
    {
      name: "allows null for a list with one count",
      code: "async function load(pool, id) { if (!id) return null; try { const { rows } = await pool.query('SELECT COUNT(*) AS n FROM messages'); return rows[0] ?? null; } catch { return null; } }",
    },
    {
      name: "allows null for a tagged count",
      code: "async function load(sql, id) { if (!id) return null; try { const [row] = await sql`SELECT COUNT(*) AS n FROM messages`; return row ?? null; } catch { return null; } }",
    },
    {
      name: "allows zero for a maximum with another default",
      code: "async function load(db, id) { if (!id) return 0; try { const row = await db.prepare(`SELECT COALESCE(MAX(seq), -1) AS m FROM events`).first(); return row?.m ?? 0; } catch { return 0; } }",
    },
    {
      name: "does not guess the value of several aggregates",
      code: "async function load(db, id) { if (!id) return 0; try { const row = await db.prepare(`SELECT MAX(seq) AS m, COUNT(*) AS n FROM events`).first(); return row?.m ?? 0; } catch { return 0; } }",
    },
    {
      name: "does not guess a count over groups",
      code: "async function load(db, id) { if (!id) return 0; try { const row = await db.prepare(`SELECT COUNT(*) AS n FROM (SELECT id FROM calls GROUP BY id)`).first(); return row?.n ?? 0; } catch { return 0; } }",
    },
    {
      name: "allows null for a count that only has groups in a subquery",
      code: "async function load(db, id) { if (!id) return null; try { const row = await db.prepare(`SELECT COUNT(*) AS n FROM calls WHERE room IN (SELECT room FROM events GROUP BY room)`).first(); return row?.n ?? null; } catch { return null; } }",
    },
    {
      name: "does not follow a wait that may fail after the try",
      code: "async function load(db, id) { if (!id) return null; let row; try { row = await db.prepare(`SELECT v FROM tenants WHERE id = ?`).bind(id).first(); } catch { return null; } await saving; return row; }",
    },
    {
      name: "does not follow a number that a skipped branch counts up",
      code: "async function load(db, id) { try { let found = 0; const row = await db.prepare(`SELECT v FROM tenants WHERE id = ?`).bind(id).first(); if (id) found++; return found; } catch { return 0; } }",
    },
    {
      name: "allows a count that is read by its column",
      code: "async function load(db, id) { if (!id) return null; try { return await db.prepare(`SELECT COUNT(*) AS n FROM calls`).first('n'); } catch { return null; } }",
    },
    {
      name: "allows a reason above the read",
      code: "async function load(db, id) { if (!id) return null; try { // Older tenants have no nicknames table.\n const row = await db.prepare(`SELECT v FROM nicknames`).first(); return row?.v ?? null; } catch { return null; } }",
    },
    {
      name: "allows a reason behind the closing brace",
      code: "async function load(db, id) { try { const row = await db.prepare(`SELECT v FROM tenants WHERE id = ?`).bind(id).first(); return row?.v ?? null; } catch { return null; } // the greeting then has no name\n }",
    },
    {
      name: "allows an object that says false",
      code: "async function load(db, id) { try { const row = await db.prepare(`SELECT v FROM tenants WHERE id = ?`).bind(id).first(); if (row === null) return { ok: false }; return { ok: row.v !== '' }; } catch { return { ok: false }; } }",
    },
    {
      name: "allows a claim that locks",
      code: "async function load(db, id) { if (!id) return null; try { const row = await db.prepare(`SELECT v FROM jobs LIMIT 1 FOR UPDATE SKIP LOCKED`).first(); return row?.v ?? null; } catch { return null; } }",
    },
    {
      name: "allows a query that takes the next number",
      code: "async function load(db, id) { if (!id) return null; try { const row = await db.prepare(`SELECT nextval('invoice_seq') AS v FROM tenants`).first(); return row?.v ?? null; } catch { return null; } }",
    },
    {
      name: "allows other answers than an empty one for a failed SQL read",
      code: "async function label(db) { try { const row = await db.prepare(`SELECT name FROM brands`).first(); return row?.name ?? 'Sarj'; } catch { return 'Sarj'; } }",
    },
    {
      name: "ignores a SQL read after the try",
      code: "async function find(db, id) { if (!id) return null; try { const row = await db.prepare(`SELECT owner FROM calls WHERE id = ?`).bind(id).first(); if (row) return row.owner; } catch { return null; } const old = await db.prepare(`SELECT owner FROM old_calls WHERE id = ?`).bind(id).first(); return old; }",
    },
  ],
  invalid: [
    ...FAILED_READS.map(([name, code]) => ({ name: `reports a failed SQL read as no row: ${name}`, code, errors: [{ messageId: "failedReadAsNoRow" as const }] })),
    {
      name: "reports beside a safe parse whose failure throws",
      code: "async function read(url) { try { const reply = await fetch(url); const parsed = Reply.safeParse(await reply.json()); if (!parsed.success) throw new Error('bad'); return parsed.data; } catch { return undefined; } }",
      errors: [{ messageId: "noSentinelReturn" }],
    },
    {
      name: "reports beside the data of a successful safe parse",
      code: "async function read(url) { try { const reply = await fetch(url); const parsed = Reply.safeParse(await reply.json()); if (parsed.success) return parsed.data; throw parsed.error; } catch { return undefined; } }",
      errors: [{ messageId: "noSentinelReturn" }],
    },
    {
      name: "reports beside a safe parse whose failure calls a helper",
      code: "async function read(url) { try { const reply = await fetch(url); const parsed = Reply.safeParse(await reply.json()); return parsed.success ? parsed.data : fail(); } catch { return undefined; } }",
      errors: [{ messageId: "noSentinelReturn" }],
    },
    {
      name: "reports beside a safe parse whose error throws",
      code: "async function read(url) { try { const reply = await fetch(url); const parsed = Reply.safeParse(await reply.json()); if (parsed.error) throw parsed.error; return parsed.data; } catch { return undefined; } }",
      errors: [{ messageId: "noSentinelReturn" }],
    },
    {
      name: "does not read the data of another call as undefined",
      code: "async function read(url) { try { const reply = await fetch(url); return load(await reply.json()).data; } catch { return undefined; } }",
      errors: [{ messageId: "noSentinelReturn" }],
    },
    {
      name: "does not read another field of a safe parse as undefined",
      code: "async function read(url) { try { const reply = await fetch(url); return Reply.safeParse(await reply.json()).success; } catch { return undefined; } }",
      errors: [{ messageId: "noSentinelReturn" }],
    },
    {
      name: "does not infer reporting from an unresolved computed method",
      code: "function load(method) { try { return read(); } catch (error) { console[method](error); return null; } }",
      errors: [{ messageId: "noSentinelReturn" }],
    },

    { name: "reports the documented silent fallback", code: "function load() { try { return read(); } catch { return null; } }", errors: [{ messageId: "noSentinelReturn" }] },
    {
      name: "does not exempt a deliberate Error throw when the caught value is ignored",
      code: "function f() { try { throw Error(); } catch (error) { return null; } }",
      errors: [{ messageId: "noSentinelReturn" }],
    },
    {
      name: "does not exempt an operational throw merely because the caught value is read",
      code: "function f() { try { throw run(); } catch (error) { inspect(error); return null; } }",
      errors: [{ messageId: "noSentinelReturn" }],
    },
    {
      name: "reports a nullable sentinel behind an as assertion",
      code: "function load() { try { return read(); } catch { return null as User | null; } }",
      errors: [{ messageId: "noSentinelReturn" }],
    },
    {
      name: "reports an empty object behind an angle-bracket assertion",
      code: "function load() { try { return read(); } catch { return <Config>{}; } }",
      errors: [{ messageId: "noSentinelReturn" }],
    },
    {
      name: "reports an empty array behind satisfies",
      code: "function load() { try { return read(); } catch { return [] satisfies Row[]; } }",
      errors: [{ messageId: "noSentinelReturn" }],
    },
    {
      name: "reports a nullable return from a predicate-named function",
      code: "function isReady(p) { try { return load(p); } catch { return null; } }",
      errors: [{ messageId: "noSentinelReturn" }],
    },
    {
      name: "reports an empty collection from a non-predicate",
      code: "async function loadRows(p) { try { return await query(p); } catch { return []; } }",
      errors: [{ messageId: "noSentinelReturn" }],
    },
    {
      name: "does not mistake an object key for a caught-error read",
      code: "function a() { try { return risky(); } catch (error) { logCounter({ error: 1 }); return null; } }",
      errors: [{ messageId: "noSentinelReturn" }],
    },
    {
      name: "does not mistake a nested object key for a caught-error read",
      code: "function b() { try { return risky(); } catch (error) { captureMetric({ tags: { error: 1 } }); return null; } }",
      errors: [{ messageId: "noSentinelReturn" }],
    },
    {
      name: "does not mistake another object's property for the caught error",
      code: "function c() { try { return risky(); } catch (err) { reportStatus(response.err); return null; } }",
      errors: [{ messageId: "noSentinelReturn" }],
    },
    {
      name: "does not hide an earlier operational failure behind a later parse",
      code: "function readConfig(path) { try { const text = read(path); return JSON.parse(text); } catch { return null; } }",
      errors: [{ messageId: "noSentinelReturn" }],
    },
    {
      name: "does not treat an arbitrary getItem call as browser-storage parsing",
      code: "function readConfig(db) { try { return JSON.parse(db.getItem('config')); } catch { return null; } }",
      errors: [{ messageId: "noSentinelReturn" }],
    },
    {
      name: "does not treat an ordinary empty result as permission to hide failure",
      code: "async function readAll() { if (!configured()) return []; try { return await storage.getAll(); } catch { return []; } }",
      errors: [{ messageId: "noSentinelReturn" }],
    },
    {
      name: "does not count a shadowing callback parameter as the caught error",
      code: "function d() { try { return risky(); } catch (error) { logAll(items.map((error) => error.id)); return null; } }",
      errors: [{ messageId: "noSentinelReturn" }],
    },

    {
      name: "does not treat a parse inside a nested callback as safe parsing",
      code: `
        function load(items) {
          try { return items.map((item) => JSON.parse(item)); }
          catch { return null; }
        }
      `,
      errors: [{ messageId: "noSentinelReturn" }],
    },
    {
      name: "reports a declared nullable accessor contract",
      code: `
        async function fetchThing(id: string): Promise<Thing | undefined> {
          try { return await load(id); }
          catch { return undefined; }
        }
      `,
      errors: [{ messageId: "noSentinelReturn" }],
    },
    {
      code: `
        function f() {
          try { return run(); }
          catch (e) { return null; }
        }
      `,
      errors: [{ messageId: "noSentinelReturn" }],
    },

    {
      code: `
        function f() {
          try { return run(); }
          catch (e) { return undefined; }
        }
      `,
      errors: [{ messageId: "noSentinelReturn" }],
    },

    {
      code: `
        function f() {
          try { return run(); }
          catch (e) { return false; }
        }
      `,
      errors: [{ messageId: "noSentinelReturn" }],
    },

    {
      code: `
        function f() {
          try { return fetchRows(); }
          catch (e) { return []; }
        }
      `,
      errors: [{ messageId: "noSentinelReturn" }],
    },

    {
      code: `
        function f() {
          try { return fetchMap(); }
          catch (e) { return {}; }
        }
      `,
      errors: [{ messageId: "noSentinelReturn" }],
    },

    {
      code: `
        function f() {
          try { return run(); }
          catch (e) {
            cleanup();
            return [];
          }
        }
      `,
      errors: [{ messageId: "noSentinelReturn" }],
    },
    {
      name: "requires the configured logging function to be called",
      code: `
        async function scan(repo) {
          try { return await list(repo); }
          catch (err) {
            track('pr_scan.started', { repo });
            return null;
          }
        }
      `,
      options: [{ logFunctions: ["emit"] }],
      errors: [{ messageId: "noSentinelReturn" }],
    },
    {
      name: "requires a bound caught error to reach the logging call",
      code: `
        function load() {
          try { return read(); }
          catch (error) {
            logger.warn("load failed");
            return null;
          }
        }
      `,
      errors: [{ messageId: "noSentinelReturn" }],
    },
    {
      name: "reports a body decoder when the try also performs I/O",
      code: `
        async function load(url) {
          try {
            const res = await fetch(url);
            return await res.json();
          } catch { return null; }
        }
      `,
      errors: [{ messageId: "noSentinelReturn" }],
    },
    {
      name: "reports a declared nullable return contract",
      code: `
        async function fetchThing(id: string): Promise<Thing | null> {
          try { return await load(id); }
          catch { return null; }
        }
      `,
      errors: [{ messageId: "noSentinelReturn" }],
    },

    {
      code: `
        function f() {
          try { return run(); }
          catch (e) {
            const onError = () => { throw e; };
            register(onError);
            return null;
          }
        }
      `,
      errors: [{ messageId: "noSentinelReturn" }],
    },
  ],
});

ruleTester().run("no-sentinel-return-on-catch", rule, {
  valid: [
    {"name":"reported-fallback","filename":"src/load.ts","code":"function load() { try { return read(); } catch (error) { logger.warn('load failed', error); return null; } }"},
    {"name":"reported-fallback-static-member","filename":"src/load.ts","code":"function load() { try { return read(); } catch (error) { logger[\"warn\"]('load failed', error); return null; } }"},
  ],
  invalid: [
    {"name":"silent-fallback","filename":"src/load.ts","code":"function load() { try { return read(); } catch { return null; } }","errors":1},
  ],
});

const lookup = (statements: string) => `async function load(id) { try { ${statements} return row?.name ?? null; } catch { return null; } }`;

function expectLintsWithoutCrash(source: string) {
  const directory = mkdtempSync(join(tmpdir(), "no-row-return-"));
  try {
    writeFileSync(join(directory, "oxlint.json"), JSON.stringify({
      categories: { correctness: "off" }, plugins: [], jsPlugins: [{ name: "@sarj", specifier: join(import.meta.dirname, "../../dist/index.js") }],
      rules: { "@sarj/no-sentinel-return-on-catch": "error", "@sarj/no-split-sql-writes": "error" },
    }));
    writeFileSync(join(directory, "load.ts"), source);
    const lint = spawnSync(process.execPath, [join(import.meta.dirname, "../../node_modules/oxlint/bin/oxlint"), "-c", "oxlint.json", "--format=json", "load.ts"],
      { cwd: directory, encoding: "utf8", timeout: 20_000 });
    expect(lint.error).toBeUndefined();
    expect(lint.stdout).not.toContain("Error running JS plugin");
    expect(JSON.parse(lint.stdout)).toMatchObject({ "number_of_files": 1 });
  } finally {
    rmSync(directory, { recursive: true });
  }
}

it("ends for constants that refer to themselves or grow with every use", () => {
  const nested = Array.from({ length: 40 }, (_, index) => `const c${String(index + 1)} = { a: c${String(index)}, b: c${String(index)} };`).join(" ");
  const text = Array.from({ length: 40 }, (_, index) => `const c${String(index + 1)} = c${String(index)} + c${String(index)};`).join(" ");
  expectLintsWithoutCrash([
    lookup("const stmt = stmt.bind(id); const row = await stmt.first();"),
    lookup("const next = query.bind(id); const query = next.limit(1); const row = await query.first();"),
    lookup(`const c0 = { a: null }; ${nested} const row = await db.prepare("SELECT name FROM users").first(); if (!row) return c40;`),
    lookup(`const c0 = "x"; ${text} const row = await db.prepare("SELECT name FROM users WHERE id = " + c40).first(); if (row === c40) return c40;`),
    "async function move(id) { const pool = pool.pick(id); await pool.query(QUERY, id); await pool.query(QUERY, id); } const QUERY = `UPDATE a SET b = 1` + QUERY;",
  ].join("\n"));
});

it("reads a call chain deeper than recursion can follow", () => {
  expectLintsWithoutCrash(lookup(`const row = await db.prepare("SELECT name FROM users").first(); const x = id${Array.from({ length: 1000 }, (_, index) => `.a${String(index)}(id)`).join("")};`));
});
