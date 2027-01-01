import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-default-in-sql-coalesce.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

const reported = (column: string, fn = "COALESCE") => [{ messageId: "noDefaultInSqlCoalesce", data: { column, fn } }];

ruleTester().run("no-default-in-sql-coalesce", rule, {
  valid: [
    {
      name: "first-write-wins UPDATE with stored column first",
      code: `
        async function close(db, id) {
          await db.prepare("UPDATE call_logs SET ended_at = COALESCE(ended_at, ?) WHERE id = ?")
            .bind(new Date().toISOString(), id).run();
        }
      `,
    },
    {
      name: "first-write-wins upsert with table.col first",
      code: `
        async function save(db, id, dir) {
          await db.prepare(\`
            INSERT INTO calls (id, direction) VALUES (?, ?)
            ON CONFLICT(id) DO UPDATE SET direction = COALESCE(calls.direction, excluded.direction)
          \`).bind(id, dir ?? "inbound").run();
        }
      `,
    },
    {
      name: "nullable fallback ?? null in UPDATE",
      code: `
        async function update(db, id, phone, endedAt) {
          await db.prepare("UPDATE calls SET phone = COALESCE(?, phone), ended_at = COALESCE(?, ended_at) WHERE id = ?")
            .bind(phone ?? null, endedAt || null, id).run();
        }
      `,
    },
    {
      name: "nullable ternary with JSON.stringify or null",
      code: `
        async function update(db, id, messages) {
          const transcript = messages.length > 0 ? JSON.stringify(messages) : null;
          await db.prepare("UPDATE calls SET transcript = COALESCE(?, transcript) WHERE id = ?")
            .bind(transcript, id).run();
        }
      `,
    },
    {
      name: "unknown parameter or helper call stays silent",
      code: `
        async function update(db, id, status, data) {
          await db.prepare("UPDATE calls SET status = COALESCE(?, status), csat = COALESCE(?, csat) WHERE id = ?")
            .bind(status, readCsat(data), id).run();
        }
      `,
    },
    {
      name: "optional chaining stays silent",
      code: `
        async function update(db, id, data) {
          await db.prepare("UPDATE calls SET status = COALESCE(?, status) WHERE id = ?")
            .bind(data?.status?.trim(), id).run();
        }
      `,
    },
    {
      name: "JSON.stringify of potentially undefined parameter or with replacer stays silent",
      code: `
        async function update(db, id, payload, data) {
          await db.query("UPDATE calls SET meta = COALESCE($1, meta) WHERE id = $2", [JSON.stringify(payload), id]);
          const filtered = JSON.stringify({ ...data }, (_k, v) => (v === "" ? undefined : v));
          await db.query("UPDATE calls SET meta = COALESCE($2, meta) WHERE id = $1", [id, filtered]);
        }
      `,
    },
    {
      name: "query(sql, params, options) and dynamic params array/options object stay silent",
      code: `
        async function update(client, id, status, patch, list, signal) {
          await client.query(
            "UPDATE calls SET status = COALESCE($2, status) WHERE id = $1",
            [id, status ?? null],
            { timeout: 5000 },
          );
          await client.query("UPDATE calls SET status = COALESCE(?, status) WHERE id = ?", Object.values(patch));
          await client.query("UPDATE calls SET status = COALESCE($1, status) WHERE id = $2", Array.from(list));
          await client.execute("UPDATE calls SET status = COALESCE(?, status) WHERE id = ?", { signal });
        }
      `,
    },
    {
      name: "custom domain object methods matching string method names stay silent",
      code: `
        interface CacheLike { replace(k: string): string | null; join(g: string): string | null; split(k: string): string | null; }
        async function update(db, cache: CacheLike, id: string) {
          await db.prepare("UPDATE calls SET a = COALESCE(?, a), b = COALESCE(?, b), c = COALESCE(?, c) WHERE id = ?")
            .bind(cache.replace(id), cache.join(id), cache.split(id), id).run();
        }
      `,
    },
    {
      name: "quoted keyword column 'case' does not leak WHERE COALESCE into SET",
      code: `
        async function update(db, id, nextCase) {
          await db.prepare('UPDATE tickets SET "case" = ? WHERE id = ? AND "case" = COALESCE(?, "case")')
            .bind(nextCase, id, "fallback").run();
        }
      `,
    },
    {
      name: "standard SQL backslash literal does not eat closing quote or shift placeholders",
      code: `
        async function update(db, id, dir) {
          await db.prepare(\`UPDATE paths SET sep = '\\\\', hint = 'what?', dir = COALESCE(?, dir), updated_at = ? WHERE id = ?\`)
            .bind(dir ?? null, new Date().toISOString(), id).run();
        }
      `,
    },
    {
      name: "COALESCE with different fallback column or literal fallback stays silent",
      code: `
        async function update(db, id, nickname, status) {
          await db.prepare("UPDATE users SET display_name = COALESCE(?, legal_name) WHERE id = ?")
            .bind(nickname ?? "guest", id).run();
          await db.prepare("UPDATE calls SET status = COALESCE(?, 'unknown') WHERE id = ?")
            .bind(status ?? "complete", id).run();
        }
      `,
    },
    {
      name: "NULLIF converts sentinel back to NULL",
      code: `
        async function update(db, id, list) {
          await db.prepare(\`
            INSERT INTO calls (id, transcript) VALUES (?, ?)
            ON CONFLICT(id) DO UPDATE SET transcript = COALESCE(NULLIF(excluded.transcript, '[]'), calls.transcript)
          \`).bind(id, JSON.stringify(list ?? [])).run();
        }
      `,
    },
    {
      name: "CASE WHEN guards excluded or positional ? sentinel before COALESCE",
      code: `
        async function update(db, id, list) {
          const json = JSON.stringify(list ?? []);
          await db.prepare(\`
            INSERT INTO calls (id, transcript) VALUES (?, ?)
            ON CONFLICT(id) DO UPDATE SET
              transcript = CASE WHEN excluded.transcript = '[]' THEN calls.transcript ELSE COALESCE(excluded.transcript, calls.transcript) END
          \`).bind(id, json).run();
          await db.prepare(\`
            UPDATE calls SET transcript = CASE WHEN ? = '[]' THEN transcript ELSE COALESCE(?, transcript) END WHERE id = ?
          \`).bind(json, json, id).run();
        }
      `,
    },
    {
      name: "reassigned let with nullable write abstains",
      code: `
        async function update(db, id, input) {
          let status = "pending";
          if (input) status = input.status;
          await db.prepare("UPDATE calls SET status = COALESCE(?, status) WHERE id = ?")
            .bind(status, id).run();
        }
      `,
    },
    {
      name: "destructuring default and falsy || null can still be null",
      code: `
        async function update(db, id, input) {
          const { direction = "inbound" } = input;
          const note = String(input) || null;
          await db.prepare("UPDATE calls SET direction = COALESCE(?, direction), note = COALESCE(?, note) WHERE id = ?")
            .bind(direction, note, id).run();
        }
      `,
    },
    {
      name: "dynamic spread and mutated const array (including 2nd-arg helper) abstain",
      code: `
        async function update(db, id, flag, phone, args) {
          await db.prepare("UPDATE calls SET status = COALESCE(?, status) WHERE id = ?").bind(...args, "done").run();
          const values = [phone ?? null, "fallback"];
          prependIfNeeded(flag, values);
          await db.run("UPDATE call_logs SET phone = COALESCE(?, phone), ended_at = COALESCE(?, ended_at) WHERE id = ?", ...values, id);
        }
      `,
    },
    {
      name: "mismatched INSERT count, multi-row INSERT, and dynamic SQL before ? abstain",
      code: `
        async function upsert(db, id1, id2, extraSet, maybeNull) {
          await db.prepare("INSERT INTO calls (id, direction) VALUES (?) ON CONFLICT(id) DO UPDATE SET direction = COALESCE(excluded.direction, calls.direction)")
            .bind(id1, "inbound").run();
          await db.prepare("INSERT INTO calls (id, direction) VALUES (?, ?), (?, ?) ON CONFLICT(id) DO UPDATE SET direction = COALESCE(excluded.direction, calls.direction)")
            .bind(id1, "inbound", id2, null).run();
          await db.prepare(\`UPDATE calls SET \${extraSet}, status = COALESCE(?, status) WHERE id = ?\`)
            .bind("other", maybeNull, id1).run();
        }
      `,
    },
    {
      name: "COALESCE in SELECT/WHERE and non-SQL logging calls are ignored",
      code: `
        async function read(db, id, pino) {
          await db.prepare("SELECT COALESCE(?, status) FROM calls WHERE id = ?").bind("open", id).first();
          await db.prepare("UPDATE calls SET updated_at = ? WHERE COALESCE(?, status) = 'open'").bind(null, "open").run();
          console.log("UPDATE calls SET status = COALESCE(?, status)", "open");
          pino.fatal("UPDATE calls SET status = COALESCE(?, status) WHERE id = ?", "db_error");
        }
      `,
    },
    {
      name: "query(sql, dynamicParams, options/callback) and db.run(sql, params, cb) stay silent",
      code: `
        async function update(client, pool, db, params) {
          await client.query("UPDATE calls SET status = COALESCE($2, status) WHERE id = $1", params, { timeout: 5000 });
          pool.query("UPDATE calls SET status = COALESCE($2, status) WHERE id = $1", params, (_err, _res) => {});
          db.run("UPDATE calls SET status = COALESCE(?, status) WHERE id = ?", params, (_err) => {});
        }
      `,
    },
    {
      name: "non-SQL strings and logs containing inline SQL literals stay silent",
      code: `
        function help() {
          console.log("Avoid: UPDATE calls SET status = COALESCE('complete', status) WHERE id = 1");
          return "Example: UPDATE calls SET ended_at = COALESCE(CURRENT_TIMESTAMP, ended_at)";
        }
      `,
    },
    {
      name: "MySQL CASE WHEN VALUES(col) guards VALUES(col) in COALESCE",
      code: `
        async function update(db, id, msgs) {
          await db.execute(
            "INSERT INTO calls (id, transcript) VALUES (?, ?) ON DUPLICATE KEY UPDATE transcript = CASE WHEN VALUES(transcript) = '[]' THEN calls.transcript ELSE COALESCE(VALUES(transcript), calls.transcript) END",
            [id, JSON.stringify(msgs ?? [])],
          );
        }
      `,
    },
    {
      name: "Object.freeze/Object.assign domain object receiver stays silent",
      code: `
        interface CacheLike { replace(k: string): string | null; }
        async function update(db, cache: CacheLike, id: string) {
          await db.prepare("UPDATE calls SET label = COALESCE(?, label) WHERE id = ?")
            .bind(Object.freeze(cache).replace(id), id).run();
        }
      `,
    },
    {
      name: "PostgreSQL :: cast followed by ->>, ||, or + stays silent",
      code: `
        async function update(pool, id, payload) {
          const json = JSON.stringify(payload ?? {});
          await pool.query("UPDATE calls SET tag = COALESCE($1::jsonb ->> 'tag', tag) WHERE id = $2", [json, id]);
          await pool.query("UPDATE calls SET label = COALESCE('p'::text || other_col, label) WHERE id = $1", [id]);
          await pool.query("UPDATE calls SET score = COALESCE($1::int + bonus, score) WHERE id = $2", [0, id]);
        }
      `,
    },
    {
      name: "SQL Simple CASE subject guard stays silent",
      code: `
        async function update(db, id, list, raw) {
          const json = JSON.stringify(list ?? []);
          await db.prepare("INSERT INTO calls (id, transcript) VALUES (?, ?) ON CONFLICT(id) DO UPDATE SET transcript = CASE excluded.transcript WHEN '[]' THEN calls.transcript ELSE COALESCE(excluded.transcript, calls.transcript) END")
            .bind(id, json).run();
          const trimmed = (raw ?? "").trim();
          await db.prepare("UPDATE calls SET summary = CASE ? WHEN '' THEN summary ELSE COALESCE(?, summary) END WHERE id = ?")
            .bind(trimmed, trimmed, id).run();
        }
      `,
    },
    {
      name: "direct SQL calls with dynamic params and trailing options object stay silent",
      code: `
        async function update(db, tx, dynamicParams) {
          await db.run("UPDATE calls SET updated_at = ?, status = COALESCE(?, status)", dynamicParams, { timeout: 5000 });
          await tx.all("UPDATE calls SET status = COALESCE($2, status) WHERE id = $1", dynamicParams, { cache: false });
          await db.prepare("UPDATE calls SET updated_at = ?, status = COALESCE(?, status)").run(dynamicParams, { timeout: 5000 });
        }
      `,
    },
    {
      name: "Object.freeze, custom normalize/Maybe.map/toJSON, logical custom receiver, and conditional var stay silent",
      code: `
        interface Normalizer { normalize(s?: string): string | null; }
        interface Maybe<T> { map<U>(fn: (x: T) => U): U | undefined; }
        interface CacheLike { replace(k: string): string | null; }
        class Payload { toJSON() { return undefined; } }
        async function update(db, id, n: Normalizer, m: Maybe<string>, c: CacheLike | null, raw, flag) {
          if (flag) { var s = "done"; }
          await db.prepare("UPDATE calls SET a = COALESCE(?, a), b = COALESCE(?, b), c = COALESCE(?, c), d = COALESCE(?, d), e = COALESCE(?, e), f = COALESCE(?, f), g = COALESCE(?, g) WHERE id = ?")
            .bind(n.normalize(raw), JSON.stringify(m.map((x) => x)), JSON.stringify(new Payload()), JSON.stringify({ toJSON: () => undefined }), JSON.stringify(Object.freeze(raw)), (c ?? "x").replace(id), s, id).run();
        }
      `,
    },
    {
      name: "qualified .case, (VALUES ...) subquery, and shared SQL constant with nullable caller stay silent",
      code: `
        const UPDATE_CALL = "UPDATE calls SET status = COALESCE(?, status) WHERE id = ?";
        async function update(db, pool, id, status: string | null) {
          await db.prepare("UPDATE tickets SET ref = t.case WHERE id = ? AND ref = COALESCE(?, ref)").bind(id, "fallback").run();
          await pool.query("UPDATE calls SET status = (VALUES (COALESCE($1, status))) WHERE id = $2", ["open", id]);
          await db.prepare(UPDATE_CALL).bind(status, id).run();
          await db.prepare(UPDATE_CALL).bind("closed", id).run();
        }
      `,
    },
    {
      name: "test and generated files are skipped",
      filename: "src/webhook.test.ts",
      code: `async function u(db, id) { await db.prepare("UPDATE calls SET status = COALESCE(?, status) WHERE id = ?").bind("open", id).run(); }`,
    },
    {
      name: "generated files are skipped",
      code: `// @generated\nasync function u(db, id) { await db.prepare("UPDATE calls SET status = COALESCE(?, status) WHERE id = ?").bind("open", id).run(); }`,
    },
  ],
  invalid: [
    {
      name: "D1 UPDATE with ?? default and new Date().toISOString()",
      code: `
        async function update(db, id, body) {
          const endedAt = body.ended_at || new Date().toISOString();
          const mod = body.module || "bank_inbound";
          await db.prepare(\`
            UPDATE call_logs SET
              phone = COALESCE(?, phone),
              ended_at = COALESCE(?, ended_at),
              module = COALESCE(?, module)
            WHERE call_id = ?
          \`).bind(body.phone ?? null, endedAt, mod, id).run();
        }
      `,
      errors: [...reported("ended_at"), ...reported("module")],
    },
    {
      name: "upsert mapping excluded.col through INSERT columns with literal slots",
      code: `
        const MODULE = "extra_support";
        async function upsert(db, id, body) {
          const eventType = body.type ?? "complete";
          const transcript = (body.messages ?? []).map((m) => m.content);
          await db.prepare(\`
            INSERT INTO calls (id, is_seed, status, total_duration, call_module, transcript, qa_status, channel, summary)
            VALUES (?, 0, ?, ?, ?, ?, 'pending', ?, ?)
            ON CONFLICT(id) DO UPDATE SET
              status = COALESCE(excluded.status, calls.status),
              total_duration = COALESCE(excluded.total_duration, calls.total_duration),
              call_module = COALESCE(excluded.call_module, calls.call_module),
              transcript = COALESCE(excluded.transcript, calls.transcript),
              channel = COALESCE(excluded.channel, calls.channel),
              summary = COALESCE(excluded.summary, calls.summary)
          \`).bind(id, body.status ?? eventType, body.duration ?? 0, body.module ?? MODULE, JSON.stringify(transcript), body.channel ?? "voice", body.summary ?? null).run();
        }
      `,
      errors: [...reported("status"), ...reported("total_duration"), ...reported("call_module"), ...reported("transcript"), ...reported("channel")],
    },
    {
      name: "string-typed parameter .slice() and .substring() are provably non-null",
      code: `
        async function upsert(db, callId: string, raw: string) {
          await db.prepare(\`
            INSERT INTO calls (call_id, raw_body) VALUES (?, ?)
            ON CONFLICT(call_id) DO UPDATE SET raw_body = COALESCE(excluded.raw_body, calls.raw_body)
          \`).bind(callId, raw.slice(0, 60_000)).run();
          await db.prepare("UPDATE calls SET " + "raw_body = COALESCE(?, raw_body) WHERE id = ?")
            .bind(raw.substring(0, 1000), callId).run();
        }
      `,
      errors: [...reported("raw_body"), ...reported("raw_body")],
    },
    {
      name: "COALESCE inside CASE whose WHEN only checks stored column",
      code: `
        async function upsert(db, id, ch) {
          await db.prepare(\`
            INSERT INTO qa_calls (id, channel) VALUES (?, ?)
            ON CONFLICT(id) DO UPDATE SET
              channel = CASE WHEN qa_calls.channel = 'app' THEN 'app' ELSE COALESCE(excluded.channel, qa_calls.channel) END
          \`).bind(id, ch ?? "voice").run();
        }
      `,
      errors: reported("channel"),
    },
    {
      name: "Postgres $N, ::text cast, writable CTE, and 3-arg COALESCE",
      code: `
        async function update(pool, id, primary, secondary) {
          await pool.query(
            "WITH updated AS (UPDATE calls SET status = COALESCE($2::text, status) WHERE id = $1 RETURNING id) SELECT id FROM updated",
            [id, primary ?? "complete"],
          );
          await pool.query(
            "UPDATE calls SET status = COALESCE($2, $3, status) WHERE id = $1",
            [id, primary ?? null, secondary ?? "complete"],
          );
        }
      `,
      errors: [...reported("status"), ...reported("status")],
    },
    {
      name: "SQLite ?N numbered placeholders and IFNULL synonym",
      code: `
        async function update(db, id, dir, count) {
          await db.prepare("UPDATE calls SET direction = COALESCE(?2, direction), total = IFNULL(?3, total) WHERE id = ?1")
            .bind(id, dir ?? "inbound", Number(count)).run();
        }
      `,
      errors: [...reported("direction"), ...reported("total", "IFNULL")],
    },
    {
      name: "tagged SQL template for UPDATE and upsert",
      code: `
        async function update(sql, id, dir) {
          await sql\`UPDATE calls SET direction = COALESCE(\${dir ?? "inbound"}, direction) WHERE id = \${id}\`;
          await sql\`INSERT INTO calls (id, direction) VALUES (\${id}, \${dir ?? "inbound"}) ON CONFLICT(id) DO UPDATE SET direction = COALESCE(excluded.direction, calls.direction)\`;
        }
      `,
      errors: [...reported("direction"), ...reported("direction")],
    },
    {
      name: "prepared statement and SQL string stored in const",
      code: `
        const UPDATE_SQL = "UPDATE calls SET status = COALESCE(?, status) WHERE id = ?";
        async function update(db, id, status) {
          const stmt = db.prepare(UPDATE_SQL);
          await stmt.bind(status ?? "done", id).run();
        }
      `,
      errors: reported("status"),
    },
    {
      name: "unmutated const array spread (including read-only .length) into run()",
      code: `
        async function update(sql, id, body) {
          const values = [body.phone ?? null, body.ended_at ?? new Date().toISOString()];
          if (values.length === 0) return;
          await sql.run(
            "UPDATE call_logs SET phone = COALESCE(?, phone), ended_at = COALESCE(?, ended_at) WHERE id = ?",
            ...values,
            id,
          );
        }
      `,
      errors: reported("ended_at"),
    },
    {
      name: "pg / libsql config object { text, values }",
      code: `
        async function update(client, id, status) {
          await client.query({ text: "UPDATE calls SET status = COALESCE($1, status) WHERE id = $2", values: [status || "complete", id] });
        }
      `,
      errors: reported("status"),
    },
    {
      name: "inline SQL literals, CURRENT_TIMESTAMP, and nested COALESCE in UPDATE and INSERT VALUES",
      code: `
        async function update(db, id, status) {
          await db.prepare(\`
            UPDATE calls
            SET status = COALESCE('complete', status),
                ended_at = COALESCE(CURRENT_TIMESTAMP, ended_at),
                label = COALESCE(COALESCE(?, 'default'), label)
            WHERE id = ?
          \`).bind(status ?? null, id).run();
          await db.prepare(\`
            INSERT INTO calls (id, status) VALUES (?, COALESCE(?, 'pending'))
            ON CONFLICT(id) DO UPDATE SET status = COALESCE(excluded.status, calls.status)
          \`).bind(id, status ?? null).run();
        }
      `,
      errors: [...reported("status"), ...reported("ended_at"), ...reported("label"), ...reported("status")],
    },
    {
      name: "quoted keyword column 'order' and standard SQL backslash literal",
      code: `
        async function update(db, id, ord, status, dir) {
          await db.prepare('UPDATE items SET "order" = COALESCE(?, "order"), status = COALESCE(?, status) WHERE id = ?')
            .bind(ord ?? 0, status ?? "active", id).run();
          await db.prepare(\`UPDATE paths SET sep = '\\\\', dir = COALESCE(?, dir) WHERE id = ?\`)
            .bind(dir ?? "default", id).run();
        }
      `,
      errors: [...reported("order"), ...reported("status"), ...reported("dir")],
    },
    {
      name: "reassigned let with only non-null branches and truthy LHS || null",
      code: `
        async function update(db, id, isOut) {
          let dir = "inbound";
          if (isOut) dir = "outbound";
          const fixed = "inbound" || null;
          await db.prepare("UPDATE calls SET direction = COALESCE(?, direction), channel = COALESCE(?, channel) WHERE id = ?")
            .bind(dir, fixed, id).run();
        }
      `,
      errors: [...reported("direction"), ...reported("channel")],
    },
    {
      name: "table alias, comments/quotes with ?, and JSON.stringify(null, null, 2)",
      code: `
        async function update(db, id, status) {
          await db.prepare("-- comment ?\\nUPDATE public.calls AS c SET note = 'what?', status = COALESCE(?, c.status), meta = COALESCE(?, c.meta) WHERE c.id = ?")
            .bind(String(status), JSON.stringify(null, null, 2), id).run();
        }
      `,
      errors: [...reported("status"), ...reported("meta")],
    },
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-default-in-sql-coalesce"])).resolves.toBeGreaterThan(0);
});
