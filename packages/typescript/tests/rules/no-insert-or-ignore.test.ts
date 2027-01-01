import rule from "../../src/rules/no-insert-or-ignore.js";
import { ruleTester } from "./_tester.js";

const INSERT = "INSERT OR IGNORE INTO runs (id) VALUES (?)";
const prepared = (sql: string) => `db.prepare(${JSON.stringify(sql)}).run();`;
const silent = (name: string, code: string, filename = "src/store.ts") => ({ name, code, filename });
const reported = (name: string, code: string) => ({ name, code, filename: "src/store.ts", errors: [{ messageId: "insertOrIgnore" as const }] });

ruleTester({ lang: "ts" }).run("no-insert-or-ignore", rule, {
  valid: [
    silent("ON CONFLICT DO NOTHING", prepared("INSERT INTO runs (id) VALUES (?) ON CONFLICT DO NOTHING")),
    silent("INSERT OR REPLACE", prepared("INSERT OR REPLACE INTO runs (id) VALUES (?)")),
    silent("the MySQL form", prepared("INSERT IGNORE INTO runs (id) VALUES (?)")),
    silent("a row of defaults, which cannot have ON CONFLICT", prepared("INSERT OR IGNORE INTO runs DEFAULT VALUES")),
    silent("an SQL comment", prepared("SELECT id FROM runs -- INSERT OR IGNORE INTO runs (id)")),
    silent("an SQL value", prepared("UPDATE notes SET body = '; INSERT OR IGNORE INTO runs (id)'")),
    silent("prose that names the statement", 'log("This used INSERT OR IGNORE INTO runs (id) before");'),
    silent("prose that starts with the statement", 'log("INSERT OR IGNORE INTO hides errors");'),
    silent("a code comment", `// ${INSERT}\nsave();`),
    silent("a test", prepared(INSERT), "src/store.test.ts"),
  ],
  invalid: [
    reported("a prepared statement", prepared(INSERT)),
    reported("lower case over two lines", "db.exec(`\n  insert or ignore\n  into runs (id) values (1)`);"),
    reported("a tagged template", "sql`INSERT OR IGNORE INTO runs (id) VALUES (${id})`;"),
    reported("a table name from a value", "db.prepare(`INSERT OR IGNORE INTO ${table} (id) VALUES (?)`);"),
    reported("a quoted table name", prepared('INSERT OR IGNORE INTO "runs" (id) VALUES (?)')),
    reported("a table name in backticks", prepared("INSERT OR IGNORE INTO `runs` VALUES (?)")),
    reported("rows from a query", prepared("INSERT OR IGNORE INTO runs SELECT id FROM old_runs")),
    reported("a later statement", prepared(`DELETE FROM runs; ${INSERT}`)),
    reported("a statement after WITH", prepared("WITH old AS (SELECT 1 AS id) INSERT OR IGNORE INTO runs (id) SELECT id FROM old")),
    reported("joined strings", 'db.prepare("INSERT OR IGNORE INTO runs (id) " + "VALUES (?)");'),
    reported("joined with an unknown part", 'db.prepare("INSERT OR IGNORE INTO " + table + " (id) VALUES (?)");'),
    reported("a constant", `const ADD = "${INSERT}";`),
  ],
});
