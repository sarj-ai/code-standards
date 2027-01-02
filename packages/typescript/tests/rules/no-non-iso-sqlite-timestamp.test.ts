import rule from "../../src/rules/no-non-iso-sqlite-timestamp.js";
import { ruleTester } from "./_tester.js";

const DEEP_NESTED_SQL = (() => {
  const repeated = "datetime(x) >= datetime('now', '-1 day') AND ".repeat(200);
  const nested = `${"(".repeat(2000)}${repeated}datetime(x) >= datetime('now')${")".repeat(2000)}`;
  return `db.prepare("SELECT id FROM events WHERE ${nested}").all();`;
})();

const DEEP_COALESCE_SQL = (() => {
  const inner = `${"(".repeat(1000)}x${")".repeat(1000)}`;
  const repeated = `datetime('now') = COALESCE(datetime(${inner}), datetime(y)) AND `.repeat(40);
  return `db.prepare("SELECT id FROM events WHERE ${repeated}1 = 1").all();`;
})();

const silent = (name: string, code: string, filename = "src/store.ts") => ({ name, code, filename });
const badDatetime = (name: string, code: string) => ({
  name,
  code,
  filename: "src/store.ts",
  errors: [{ messageId: "sqliteDatetimeNow" as const }],
});
const badCurrentTimestamp = (name: string, code: string) => ({
  name,
  code,
  filename: "src/store.ts",
  errors: [{ messageId: "sqliteCurrentTimestamp" as const }],
});

ruleTester({ lang: "ts" }).run("no-non-iso-sqlite-timestamp", rule, {
  valid: [
    silent(
      "strftime ISO-8601 with milliseconds",
      'db.prepare("UPDATE jobs SET updated_at = strftime(\'%Y-%m-%dT%H:%M:%fZ\', \'now\') WHERE id = ?").bind(id).run();',
    ),
    silent(
      "CREATE TABLE DEFAULT (strftime(...)) with parentheses",
      'const SCHEMA = `CREATE TABLE runs (id TEXT PRIMARY KEY, created_at TEXT NOT NULL DEFAULT (strftime(\'%Y-%m-%dT%H:%M:%fZ\', \'now\')))`;',
    ),
    silent(
      "strftime ISO-8601 with modifier",
      'db.prepare("SELECT id FROM events WHERE received_at >= strftime(\'%Y-%m-%dT%H:%M:%fZ\', \'now\', \'-14 days\')").all();',
    ),
    silent(
      "strftime wrapping datetime('now')",
      'db.prepare("SELECT strftime(\'%Y-%m-%dT%H:%M:%fZ\', datetime(\'now\', \'-1 day\')) FROM jobs").all();',
    ),
    silent(
      "strftime wrapping CURRENT_TIMESTAMP",
      'db.prepare("SELECT strftime(\'%Y-%m-%dT%H:%M:%fZ\', CURRENT_TIMESTAMP) FROM jobs").all();',
    ),
    silent(
      "replace(CURRENT_TIMESTAMP, ' ', 'T') || 'Z' ISO conversion",
      'db.prepare("UPDATE jobs SET updated_at = replace(CURRENT_TIMESTAMP, \' \', \'T\') || \'Z\' WHERE id = ?").bind(id).run();',
    ),
    silent(
      "replace(CURRENT_TIMESTAMP, ' ', 'T') || '+00:00' ISO conversion",
      'db.prepare("UPDATE jobs SET updated_at = replace(CURRENT_TIMESTAMP, \' \', \'T\') || \'+00:00\' WHERE id = ?").bind(id).run();',
    ),
    silent(
      "strftime date-only %Y-%m-%d is allowed",
      'db.prepare("SELECT strftime(\'%Y-%m-%d\', datetime(\'now\')) FROM jobs").all();',
    ),
    silent(
      "strftime time-only %H:%M is allowed",
      'db.prepare("SELECT strftime(\'%H:%M\', datetime(\'now\')) FROM jobs").all();',
    ),
    silent(
      "replace(datetime('now', ...), ' ', 'T') || 'Z' ISO conversion",
      'db.prepare("SELECT replace(datetime(\'now\', \'-1 day\'), \' \', \'T\') || \'Z\' FROM jobs").all();',
    ),
    silent(
      "substr(datetime('now', ...), 1, 10) date-only slice",
      'db.prepare("SELECT substr(datetime(\'now\', \'-1 day\'), 1, 10) FROM jobs").all();',
    ),
    silent(
      "substring(CURRENT_TIMESTAMP, 1, 7) year-month slice",
      'db.prepare("SELECT substring(CURRENT_TIMESTAMP, 1, 7) FROM jobs").all();',
    ),
    silent(
      "unixepoch wrapping datetime('now')",
      'db.prepare("SELECT unixepoch(datetime(\'now\')) FROM jobs").first();',
    ),
    silent(
      "julianday wrapping datetime('now')",
      'db.prepare("SELECT julianday(datetime(\'now\')) - julianday(created_at) FROM jobs").first();',
    ),
    silent(
      "date and time wrapping datetime('now')",
      'db.prepare("SELECT date(datetime(\'now\')), time(datetime(\'now\')) FROM jobs").first();',
    ),
    silent(
      "date('now') and CURRENT_DATE",
      'db.prepare("SELECT date(\'now\'), CURRENT_DATE FROM jobs").all();',
    ),
    silent(
      "time('now') and CURRENT_TIME",
      'db.prepare("SELECT time(\'now\'), CURRENT_TIME FROM jobs").all();',
    ),
    silent(
      "datetime on a column without 'now'",
      'db.prepare("SELECT datetime(created_at) FROM jobs").all();',
    ),
    silent(
      "datetime(col) compared against datetime('now', ...)",
      'db.prepare("SELECT id FROM events WHERE datetime(received_at) >= datetime(\'now\', \'-6 hours\')").all();',
    ),
    silent(
      "datetime('now', ...) compared against datetime(col)",
      'db.prepare("SELECT id FROM events WHERE datetime(\'now\', \'-6 hours\') <= datetime(received_at)").all();',
    ),
    silent(
      "datetime(col) compared against CURRENT_TIMESTAMP",
      'db.prepare("SELECT id FROM events WHERE datetime(expires_at) < CURRENT_TIMESTAMP").all();',
    ),
    silent(
      "CURRENT_TIMESTAMP compared against datetime(col)",
      'db.prepare("SELECT id FROM events WHERE CURRENT_TIMESTAMP > datetime(expires_at)").all();',
    ),
    silent(
      "datetime(col) BETWEEN datetime('now', ...) AND datetime('now')",
      'db.prepare("SELECT id FROM events WHERE datetime(received_at) BETWEEN datetime(\'now\', \'-7 days\') AND datetime(\'now\')").all();',
    ),
    silent(
      "datetime(col) BETWEEN datetime('now', ...) AND CURRENT_TIMESTAMP",
      'db.prepare("SELECT id FROM events WHERE datetime(received_at) BETWEEN datetime(\'now\', \'-7 days\') AND CURRENT_TIMESTAMP").all();',
    ),
    silent(
      "grouped (datetime(col)) compared against datetime('now')",
      'db.prepare("SELECT id FROM events WHERE (datetime(received_at)) >= datetime(\'now\', \'-6 hours\')").all();',
    ),
    silent(
      "COALESCE(datetime(a), datetime(b)) compared against datetime('now')",
      'db.prepare("SELECT id FROM events WHERE COALESCE(datetime(updated_at), datetime(created_at)) >= datetime(\'now\', \'-6 hours\')").all();',
    ),
    silent(
      "BigQuery CURRENT_TIMESTAMP() with parentheses",
      'const sql = "INSERT INTO events (id, created_at) VALUES (@id, CURRENT_TIMESTAMP())";',
    ),
    silent(
      "Postgres/MySQL CURRENT_TIMESTAMP(6) with precision",
      'db.prepare("UPDATE events SET updated_at = CURRENT_TIMESTAMP(6) WHERE id = ?").bind(id).run();',
    ),
    silent(
      "Postgres TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP",
      'const sql = "CREATE TABLE events (id UUID PRIMARY KEY, created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP)";',
    ),
    silent(
      "Postgres TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP",
      'const sql = "CREATE TABLE events (id UUID PRIMARY KEY, created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP)";',
    ),
    silent(
      "Postgres pool.query with $1 placeholder",
      'await pool.query("UPDATE events SET updated_at = CURRENT_TIMESTAMP WHERE id = $1", [id]);',
    ),
    silent(
      "Postgres import suppresses bare CURRENT_TIMESTAMP",
      'import { Pool } from "pg";\nconst pool = new Pool();\nconst sql = "CREATE TABLE events (created_at TEXT DEFAULT CURRENT_TIMESTAMP)";',
    ),
    silent(
      "getCloudflareContext with Postgres does not flag bare CURRENT_TIMESTAMP",
      'import { getCloudflareContext } from "@opennextjs/cloudflare";\nconst ctx = getCloudflareContext();\nawait db.query("UPDATE events SET updated_at = CURRENT_TIMESTAMP WHERE id = ?", [ctx]);',
    ),
    silent(
      "MySQL DATETIME(6) does not trigger SQLite evidence for CURRENT_TIMESTAMP",
      'const sql = "CREATE TABLE events (id INT PRIMARY KEY, expires_at DATETIME(6), created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)";',
    ),
    silent(
      "DuckDB import suppresses bare CURRENT_TIMESTAMP",
      'import duckdb from "duckdb";\nconst db = new duckdb.Database(":memory:");\ndb.prepare("UPDATE events SET updated_at = CURRENT_TIMESTAMP WHERE id = ?").run(id);',
    ),
    silent(
      "MySQL ENGINE=InnoDB and AUTO_INCREMENT",
      'const sql = "CREATE TABLE events (id INT AUTO_INCREMENT PRIMARY KEY, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP) ENGINE=InnoDB";',
    ),
    silent(
      "unrelated .prepare() and items.first() in non-SQLite file",
      'function run(items: { first(): void }, builder: { prepare(): void }) {\n  builder.prepare();\n  items.first();\n  return "UPDATE events SET updated_at = CURRENT_TIMESTAMP WHERE id = ?";\n}',
    ),
    silent(
      "generic ANSI DDL without SQLite evidence",
      'const sql = "CREATE TABLE events (id INTEGER PRIMARY KEY, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)";',
    ),
    silent(
      "SQL line comment containing DEFAULT CURRENT_TIMESTAMP",
      'db.prepare("SELECT id FROM events -- DEFAULT CURRENT_TIMESTAMP").all();',
    ),
    silent(
      "SQL block comment containing datetime('now')",
      'db.prepare("SELECT id FROM events /* datetime(\'now\') */").all();',
    ),
    silent(
      "SQL string literal mentioning datetime('now')",
      'db.prepare("INSERT INTO docs (body) VALUES (\'Use datetime(\'\'now\'\')\')").run();',
    ),
    silent(
      "non-SQL prose mentioning CURRENT_TIMESTAMP",
      'const help = "SQLite CURRENT_TIMESTAMP returns UTC without a Z suffix";',
    ),
    silent(
      "non-SQL prose mentioning datetime('now')",
      'const help = "Avoid datetime(\'now\') when storing ISO timestamps";',
    ),
    silent(
      "non-SQL English prose with where clause and datetime('now')",
      'const help = "Write a query where status = \'open\' and never use datetime(\'now\') in SQLite.";',
    ),
    silent(
      "non-SQL English prose starting with Select a date from",
      'const help = "Select a date from the picker (avoid datetime(\'now\') in SQLite).";',
    ),
    silent(
      "non-SQL docs prose mentioning backticked SQL snippets",
      'const doc = "Bare `CURRENT_TIMESTAMP` is reported for `TEXT ... DEFAULT CURRENT_TIMESTAMP` and `AUTOINCREMENT`.";',
    ),
    silent(
      "method call obj.datetime('now')",
      'const sql = "SELECT obj.datetime(\'now\') FROM events";',
    ),
    silent(
      "Zod .datetime() schema is ignored",
      'const schema = z.string().datetime();',
    ),
    silent(
      "non-SQL uppercase MD template literal",
      "const doc = MD`CREATE TABLE runs (id TEXT PRIMARY KEY, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)`;",
    ),
    silent(
      "non-SQL member template tag lit.html",
      "const doc = lit.html`CREATE TABLE runs (id TEXT PRIMARY KEY, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)`;",
    ),
    silent(
      "non-SQL member template tag css.raw",
      "const doc = css.raw`CREATE TABLE runs (id TEXT PRIMARY KEY, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)`;",
    ),
    silent(
      "Drizzle pg-core sql`CURRENT_TIMESTAMP` is not flagged",
      'import { pgTable, timestamp } from "drizzle-orm/pg-core";\nimport { sql } from "drizzle-orm";\nexport const runs = pgTable("runs", { createdAt: timestamp("created_at").default(sql`CURRENT_TIMESTAMP`) });',
    ),
    silent(
      "fixture tree file is excluded",
      'db.prepare("UPDATE jobs SET updated_at = datetime(\'now\') WHERE id = ?").bind(id).run();',
      "src/fixture/seed.ts",
    ),
    silent(
      "test file is excluded",
      'db.prepare("UPDATE jobs SET updated_at = datetime(\'now\') WHERE id = ?").bind(id).run();',
      "src/store.test.ts",
    ),
    silent(
      "Postgres body::text and CAST(... AS TEXT) in CHECK do not trigger SQLite evidence",
      'const sql = "CREATE TABLE events (id INT PRIMARY KEY, body TEXT CHECK (body::text <> \'\' AND CAST(kind AS TEXT) <> \'\'), created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)";',
    ),
    silent(
      "Postgres CAST(... AS TEXT) in CHECK without ::text does not trigger SQLite evidence",
      'const sql = "CREATE TABLE events (id INT PRIMARY KEY, created_at TIMESTAMP CHECK (CAST(kind AS TEXT) <> \'\') DEFAULT CURRENT_TIMESTAMP)";',
    ),
    silent(
      "Drizzle node-postgres import suppresses bare CURRENT_TIMESTAMP",
      'import { drizzle } from "drizzle-orm/node-postgres";\nimport { sql } from "drizzle-orm";\nvoid drizzle;\nconst expr = sql.raw("CURRENT_TIMESTAMP");',
    ),
    silent(
      "identically named variables in different functions do not cross-link prepare and run",
      'function a(builder: { prepare(): unknown }) { const job = builder.prepare(); return job; }\nfunction b(job: { run(): void }) { job.run(); return "UPDATE runs SET updated_at = CURRENT_TIMESTAMP WHERE id = ?"; }',
    ),
    silent(
      "deeply nested parentheses complete in linear time",
      DEEP_NESTED_SQL,
    ),
    silent(
      "nested COALESCE(datetime(...)) completes in linear time",
      DEEP_COALESCE_SQL,
    ),
    silent(
      "generated file is excluded",
      '// @generated\ndb.prepare("UPDATE jobs SET updated_at = datetime(\'now\') WHERE id = ?").bind(id).run();',
    ),
  ],
  invalid: [
    badCurrentTimestamp(
      "CREATE TABLE TEXT DEFAULT CURRENT_TIMESTAMP",
      'const SCHEMA = `CREATE TABLE runs (id TEXT PRIMARY KEY, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)`;',
    ),
    badCurrentTimestamp(
      "CREATE TABLE TEXT CHECK (...) DEFAULT CURRENT_TIMESTAMP",
      'const SCHEMA = `CREATE TABLE runs (id TEXT PRIMARY KEY, created_at TEXT CHECK (length(created_at) > 0) DEFAULT CURRENT_TIMESTAMP)`;',
    ),
    badDatetime(
      "CREATE TABLE DEFAULT (datetime('now'))",
      "const SCHEMA = `CREATE TABLE runs (id TEXT PRIMARY KEY, created_at TEXT NOT NULL DEFAULT (datetime('now')))`;",
    ),
    badDatetime(
      "zero-arg datetime()",
      'await db.prepare("UPDATE runs SET updated_at = datetime() WHERE id = ?").bind(id).run();',
    ),
    badDatetime(
      "datetime with leading SQL block comment before 'now'",
      "await db.prepare(\"UPDATE runs SET updated_at = datetime(/* utc */ 'now') WHERE id = ?\").bind(id).run();",
    ),
    badDatetime(
      "datetime with trailing SQL block comment after 'now'",
      "await db.prepare(\"UPDATE runs SET updated_at = datetime('now' /* utc */) WHERE id = ?\").bind(id).run();",
    ),
    badDatetime(
      "datetime with parenthesized ('now')",
      "await db.prepare(\"UPDATE runs SET updated_at = datetime(('now')) WHERE id = ?\").bind(id).run();",
    ),
    badDatetime(
      "strftime with naive space-separated format does not exempt datetime('now')",
      "await db.prepare(\"SELECT strftime('%Y-%m-%d %H:%M:%S', datetime('now')) FROM runs\").all();",
    ),
    badDatetime(
      "strftime with date+time missing Z timezone suffix does not exempt datetime('now')",
      "await db.prepare(\"SELECT strftime('%Y-%m-%dT%H:%M:%S', datetime('now')) FROM runs\").all();",
    ),
    badDatetime(
      "datetime('now') compared against concatenated datetime(col) || 'Z'",
      "await db.prepare(\"SELECT id FROM events WHERE datetime('now', '-6 hours') <= datetime(received_at) || 'Z'\").all();",
    ),
    badDatetime(
      "template fragment ${BASE_SELECT} WHERE received_at >= datetime('now', '-14 days')",
      "const query = `${BASE_SELECT} WHERE received_at >= datetime('now', '-14 days')`;",
    ),
    badDatetime(
      "template fragment ${prefix} AND created_at >= datetime('now', '-7 days')",
      "const query = `${prefix} AND created_at >= datetime('now', '-7 days')`;",
    ),
    badDatetime(
      "UPDATE with AS table alias",
      "const sql = \"UPDATE runs AS r SET updated_at = datetime('now') WHERE r.id = ?\";",
    ),
    badDatetime(
      "UPDATE with bare table alias",
      "const sql = \"UPDATE runs r SET updated_at = datetime('now') WHERE r.id = ?\";",
    ),
    badDatetime(
      "SELECT parenthesized (datetime('now'))",
      'const sql = "SELECT (datetime(\'now\'))";',
    ),
    badDatetime(
      "SELECT ${id} AS id, datetime('now') FROM runs",
      "const sql = `SELECT ${id} AS id, datetime('now') FROM runs`;",
    ),
    badDatetime(
      "SELECT string literal concat with datetime('now')",
      "const sql = \"SELECT 'lab:' || id, datetime('now') FROM runs\";",
    ),
    badDatetime(
      "SELECT arithmetic expression with datetime('now')",
      "const sql = \"SELECT 1 + 1, datetime('now') FROM runs\";",
    ),
    badCurrentTimestamp(
      "Drizzle d1 adapter with sql.raw('CURRENT_TIMESTAMP')",
      'import { drizzle } from "drizzle-orm/d1";\nimport { sql } from "drizzle-orm";\nvoid drizzle;\nconst expr = sql.raw("CURRENT_TIMESTAMP");',
    ),
    badDatetime(
      "Drizzle better-sqlite3 adapter with sql.raw('(datetime(\\'now\\'))')",
      'import { drizzle } from "drizzle-orm/better-sqlite3";\nimport { sql } from "drizzle-orm";\nvoid drizzle;\nconst expr = sql.raw("(datetime(\'now\'))");',
    ),
    badCurrentTimestamp(
      "replace without Z suffix still reports CURRENT_TIMESTAMP",
      'await db.prepare("UPDATE runs SET updated_at = replace(CURRENT_TIMESTAMP, \' \', \'T\') WHERE id = ?").bind(id).run();',
    ),
    badDatetime(
      "substr(datetime('now'), 1, 19) is not a date-only slice",
      "await db.prepare(\"SELECT substr(datetime('now'), 1, 19) FROM runs\").all();",
    ),
    badDatetime(
      "UPDATE SET datetime('now')",
      "await db.prepare(\"UPDATE runs SET updated_at = datetime('now') WHERE id = ?\").bind(id).run();",
    ),
    badDatetime(
      "UPDATE row-value SET (a, b) = (?, datetime('now'))",
      "await db.prepare(\"UPDATE runs SET (status, updated_at) = (?, datetime('now')) WHERE id = ?\").bind(status, id).run();",
    ),
    badCurrentTimestamp(
      "UPDATE SET engine = ? does not falsely trigger MySQL ENGINE= exclusion",
      'export async function save(db: D1Database, engine: string, id: string) {\n  await db.prepare("UPDATE cars SET engine = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?").bind(engine, id).run();\n}',
    ),
    badDatetime(
      "dual-DB file with Neon import still catches SQLite datetime('now')",
      'import { neon } from "@neondatabase/serverless";\nexport async function sync(db: D1Database, id: string) {\n  void neon;\n  await db.prepare("UPDATE runs SET updated_at = datetime(\'now\') WHERE id = ?").bind(id).run();\n}',
    ),
    badDatetime(
      "SQLite datetime('now') with $1 placeholder still reports",
      "const sql = \"UPDATE runs SET updated_at = datetime('now') WHERE id = $1\";",
    ),
    badCurrentTimestamp(
      "comment mentioning from 'pg' cannot poison AST import detection",
      '// migrated from "pg"\nexport async function touch(db: D1Database, id: string) {\n  await db.prepare("UPDATE runs SET updated_at = CURRENT_TIMESTAMP WHERE id = ?").bind(id).run();\n}',
    ),
    badDatetime(
      "INSERT VALUES datetime('now')",
      "await db.prepare(\"INSERT INTO runs (id, created_at) VALUES (?, datetime('now'))\").bind(id).run();",
    ),
    badDatetime(
      "WHERE range comparison against datetime('now', '-14 days')",
      "await db.prepare(\"SELECT id FROM events WHERE received_at >= datetime('now', '-14 days')\").all();",
    ),
    badDatetime(
      "raw column BETWEEN datetime('now', ...) AND datetime('now')",
      "await db.prepare(\"SELECT id FROM events WHERE received_at BETWEEN datetime('now', '-7 days') AND datetime('now')\").all();",
    ),
    badDatetime(
      "string concatenation with +",
      'const sql = "UPDATE runs " + "SET updated_at = datetime(\'now\') " + "WHERE id = ?";',
    ),
    badDatetime(
      "array fragments joined with space",
      'const sql = ["SELECT id FROM events", "WHERE received_at >= datetime(\'now\', \'-7 days\')"].join(" ");',
    ),
    badDatetime(
      "tagged sql template literal",
      "const query = sql`UPDATE runs SET updated_at = datetime('now') WHERE id = ${id}`;",
    ),
    badCurrentTimestamp(
      "Drizzle sqlite-core default(sql`CURRENT_TIMESTAMP`)",
      'import { sqliteTable, text } from "drizzle-orm/sqlite-core";\nimport { sql } from "drizzle-orm";\nexport const runs = sqliteTable("runs", { createdAt: text("created_at").default(sql`CURRENT_TIMESTAMP`) });',
    ),
    badDatetime(
      "Drizzle sqlite-core default(sql`(datetime('now'))`)",
      'import { sqliteTable, text } from "drizzle-orm/sqlite-core";\nimport { sql } from "drizzle-orm";\nexport const runs = sqliteTable("runs", { createdAt: text("created_at").default(sql`(datetime(\'now\'))`) });',
    ),
    badCurrentTimestamp(
      "D1 prepare/bind with SET updated_at = CURRENT_TIMESTAMP",
      'export async function touch(db: D1Database, id: string) {\n  await db.prepare("UPDATE runs SET updated_at = CURRENT_TIMESTAMP WHERE id = ?").bind(id).run();\n}',
    ),
    badCurrentTimestamp(
      "prepare().bind().run() without D1 type annotation",
      'await db.prepare("UPDATE runs SET updated_at = CURRENT_TIMESTAMP WHERE id = ?").bind(id).run();',
    ),
    badCurrentTimestamp(
      "local prepared statement variable with .run()",
      'const stmt = db.prepare("UPDATE runs SET updated_at = CURRENT_TIMESTAMP WHERE id = ?");\nstmt.run(id);',
    ),
    badDatetime(
      "CASE WHEN ... THEN datetime('now')",
      "const sql = \"UPDATE jobs SET completed_at = CASE WHEN status = 'done' THEN datetime('now') ELSE completed_at END WHERE id = ?\";",
    ),
    badCurrentTimestamp(
      "CREATE TABLE with table named date and TEXT DEFAULT CURRENT_TIMESTAMP",
      'const SCHEMA = "CREATE TABLE date (id TEXT PRIMARY KEY, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)";',
    ),
    badDatetime(
      "coalesce(col, other) compared against datetime('now')",
      "await db.prepare(\"SELECT id FROM events WHERE coalesce(updated_at, created_at) >= datetime('now', '-6 hours')\").all();",
    ),
    badDatetime(
      "SELECT COALESCE(?, datetime('now')) without FROM",
      'const sql = "SELECT COALESCE(?, datetime(\'now\'))";',
    ),
    badCurrentTimestamp(
      "ALTER TABLE ADD COLUMN TEXT DEFAULT CURRENT_TIMESTAMP",
      'const sql = "ALTER TABLE runs ADD COLUMN updated_at TEXT DEFAULT CURRENT_TIMESTAMP";',
    ),
    badCurrentTimestamp(
      "INSERT OR REPLACE with CURRENT_TIMESTAMP",
      'const sql = "INSERT OR REPLACE INTO runs (id, updated_at) VALUES (?, CURRENT_TIMESTAMP)";',
    ),
    badCurrentTimestamp(
      "CREATE TABLE AUTOINCREMENT with TIMESTAMP DEFAULT CURRENT_TIMESTAMP",
      'const sql = "CREATE TABLE runs (id INTEGER PRIMARY KEY AUTOINCREMENT, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)";',
    ),
    badCurrentTimestamp(
      "better-sqlite3 import enables bare CURRENT_TIMESTAMP",
      'import Database from "better-sqlite3";\nconst db = new Database(":memory:");\ndb.exec("UPDATE runs SET updated_at = CURRENT_TIMESTAMP WHERE id = 1");',
    ),
    badDatetime(
      "REPLACE INTO with double-quoted now",
      'const sql = `REPLACE INTO runs (id, updated_at) VALUES (?, datetime("now", "+5 minutes"))`;',
    ),
    badDatetime(
      "SELECT datetime('now') without FROM",
      'const sql = "SELECT datetime(\'now\') AS now";',
    ),
    badCurrentTimestamp(
      "multiple DEFAULT CURRENT_TIMESTAMP columns report once per SQL node",
      'const SCHEMA = `CREATE TABLE runs (id TEXT PRIMARY KEY, created_at TEXT DEFAULT CURRENT_TIMESTAMP, updated_at TEXT DEFAULT CURRENT_TIMESTAMP)`;',
    ),
  ],
});
