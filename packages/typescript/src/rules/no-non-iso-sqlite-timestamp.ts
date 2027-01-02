/** @fileoverview no-non-iso-sqlite-timestamp — require ISO-8601 UTC timestamps instead of SQLite `CURRENT_TIMESTAMP` or `datetime('now')`. */

import { defineRule, type ESTree, type Node, type TsVariable } from "../types.js";
import { outerExpression, parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { createSqlListener } from "../utils/sql.js";
import { findVariable, getPropertyName, staticString } from "../utils/static-string.js";

const NAME = "no-non-iso-sqlite-timestamp";

const PREFILTER_RE = /(?:(?<!\.)\bdatetime\s*\(|\bCURRENT_TIMESTAMP\b)/iu;
const CANDIDATE_RE = /\b(?:datetime\s*\(|CURRENT_TIMESTAMP\b)/giu;

const SQL_STATEMENT_RE =
  /\b(?:CREATE\s+(?:TEMP(?:ORARY)?\s+)?TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?(?:[\w.`[\]]+\s*)?(?:\(|AS\b)|ALTER\s+TABLE\s+[\w.`[\]]|INSERT\s+(?:OR\s+(?:ABORT|FAIL|IGNORE|REPLACE|ROLLBACK)\s+)?INTO\b|REPLACE\s+INTO\b|DELETE\s+FROM\b|WITH\s+(?:RECURSIVE\s+)?(?:[A-Za-z_]\w*\s+)?AS\s*\(|UPDATE\s+(?:OR\s+(?:ABORT|FAIL|IGNORE|REPLACE|ROLLBACK)\s+)?(?:[\w.`[\]]+\s+)?(?:(?:AS\s+)?[\w.`[\]]+\s+)?SET\s+(?:[\w.`[\]]+\s*|\([^)]+\)\s*)?=|DO\s+UPDATE\s+SET\b|ON\s+CONFLICT\b[^;]{0,200}\bWHERE\b)/iu;
const SQL_SELECT_RE =
  /(?:^|[;(]|\bUNION(?:\s+ALL)?)\s*SELECT\s+(?:DISTINCT\s+)?(?:\*|\(|\?|\|\||[\w.`[\]]+\s*(?:,|\|\||[+\-*/]|(?:FROM|AS)\b)|[A-Za-z_]\w*\s*\(|(?:CASE|CURRENT_TIMESTAMP)\b| {2,}FROM\b)/iu;
const SQL_FRAGMENT_RE =
  /(?:^\s*(?:\?\s*)?(?:DEFAULT\s*(?:\(\s*)?(?:CURRENT_TIMESTAMP\b|datetime\s*\()|SET\s+(?:[\w.`[\]]+\s*|\([^)]+\)\s*)?=|VALUES\s*\(|(?:WHERE|AND|OR)\b[^;]{0,400}(?:<=|>=|<>|!=|[=<>]|\bBETWEEN\b))|\bCASE\s+WHEN\b[^;]{0,200}\bTHEN\b)/iu;
const SQL_COLUMN_DEFAULT_RE =
  /(?:^|[,\n(])\s*(?:[\w`[\]]+\s+)?(?:TEXT|DATETIME|TIMESTAMP)\b[^,;.]{0,160}\bDEFAULT\s*(?:\(\s*)?(?:CURRENT_TIMESTAMP\b|datetime\s*\()/iu;
const DRIZZLE_DEFAULT_SQL_RE = /^\s*(?:CURRENT_TIMESTAMP|\(\s*CURRENT_TIMESTAMP\s*\)|\(?\s*datetime\s*\([^)]*\)\s*\)?)\s*$/iu;

const INLINE_SQLITE_RE =
  /(?:^|[,\n(]|\bADD(?:\s+COLUMN)?\b)\s*(?:(?!AS\b)[\w`[\]]+\s+)?TEXT\b[^,;.]{0,160}\bDEFAULT\s*(?:\(\s*)?CURRENT_TIMESTAMP\b|\b(?:AUTOINCREMENT|WITHOUT\s+ROWID|PRAGMA\s+\w|INSERT\s+OR\s+(?:IGNORE|REPLACE|ABORT|FAIL|ROLLBACK)|sqlite_(?:master|schema))\b/iu;
const NON_SQLITE_SQL_RE =
  /\b(?:TIMESTAMPTZ|TIMESTAMP\s+WITH\s+TIME\s+ZONE|JSONB|BIGSERIAL|SERIAL\s+PRIMARY\s+KEY|AUTO_INCREMENT|TIMESTAMP_SUB|TIMESTAMP_ADD)\b|::\s*(?:text|jsonb?|uuid|int\d*|bigint|numeric|boolean|varchar|timestamp(?:tz)?)\b|(?:\)|\bTABLE\b[^;]{0,200})\s*ENGINE\s*=|\bDECLARE\s+[A-Za-z_]\w*\s+TIMESTAMP\b|\$\d+\b/iu;

const DRIZZLE_SQLITE_PACKAGES: ReadonlySet<string> = new Set([
  "drizzle-orm/better-sqlite3", "drizzle-orm/bun-sqlite", "drizzle-orm/d1",
  "drizzle-orm/durable-sqlite", "drizzle-orm/expo-sqlite", "drizzle-orm/libsql", "drizzle-orm/sqlite-core",
]);
const SQLITE_PACKAGES: ReadonlySet<string> = new Set([
  "@libsql/client", "better-sqlite3", "bun:sqlite", "expo-sqlite", "node:sqlite", "sql.js", "sqlite3",
  ...DRIZZLE_SQLITE_PACKAGES,
]);
const NON_SQLITE_PACKAGES: ReadonlySet<string> = new Set([
  "@clickhouse/client", "@google-cloud/bigquery", "@prisma/client", "@vercel/postgres",
  "drizzle-orm/mysql-core", "drizzle-orm/mysql2", "drizzle-orm/neon-http",
  "drizzle-orm/node-postgres", "drizzle-orm/pg-core", "drizzle-orm/pglite", "drizzle-orm/postgres-js",
  "duckdb", "knex", "kysely", "mariadb", "mssql", "mysql", "mysql2", "oracledb",
  "pg", "pg-pool", "pg-promise", "postgres", "slonik", "tedious", "typeorm",
]);
const NON_SQLITE_PREFIXES: readonly string[] = [
  "@duckdb/", "@neondatabase/", "@prisma/client/", "drizzle-orm/mysql-core/",
  "drizzle-orm/mysql2/", "drizzle-orm/neon-http/", "drizzle-orm/node-postgres/",
  "drizzle-orm/pg-core/", "drizzle-orm/pglite/", "drizzle-orm/postgres-js/", "mysql2/", "pg/",
];
const SQLITE_TYPES: ReadonlySet<string> = new Set(["D1Database", "D1PreparedStatement", "D1Result"]);
const SQLITE_EXEC_METHODS: ReadonlySet<string> = new Set(["all", "bind", "first", "raw", "run"]);
const NON_SQL_TAGS: ReadonlySet<string> = new Set(["css", "dedent", "gql", "graphql", "html", "markdown", "md"]);
const ALWAYS_SAFE_WRAPPERS: ReadonlySet<string> = new Set(["date", "julianday", "time", "unixepoch"]);
const NON_CALL_PREDECESSORS: ReadonlySet<string> = new Set(["exists", "into", "on", "references", "table"]);

const COMPARISON_OP_RE = /^(?:<=|>=|<>|!=|==|[=<>])/u;
const COMPARISON_OP_END_RE = /(?:<=|>=|<>|!=|==|[=<>])$/u;
const UNSAFE_STRFTIME_FMT_RE = /%d\s+%H/u;
const STRFTIME_DATE_RE = /%[YF]/u;
const STRFTIME_TIME_RE = /%[HT]/u;
const STRFTIME_TZ_RE = /(?:Z|\+00:00|%z)/u;
const REPLACE_ISO_TAIL_RE = /,\s*(?:' '|" ")\s*,\s*(?:'T'|"T")\s*$/u;
const CONCAT_Z_SUFFIX_RE = /^\s*\|\|\s*(?:'(?:\.0+)?(?:Z|\+00:00)'|"(?:\.0+)?(?:Z|\+00:00)")/u;
const SUBSTR_DATE_TAIL_RE = /,\s*1\s*,\s*(?:4|7|10)\s*$/u;
const BETWEEN_STOP_WORDS: ReadonlySet<string> = new Set(["having", "on", "or", "select", "set", "values", "where"]);
const GROUPING_PAREN_WORDS: ReadonlySet<string> = new Set([
  "and", "as", "between", "case", "else", "having", "in", "is", "not", "on", "or", "returning", "select", "set", "then", "values", "when", "where",
]);

type MessageId = "sqliteCurrentTimestamp" | "sqliteDatetimeNow";

interface PendingSql {
  readonly sql: string;
  readonly node: Node;
  readonly original: string;
}

interface ParenIndex {
  readonly openForClose: ReadonlyMap<number, number>;
  readonly closeForOpen: ReadonlyMap<number, number>;
}

interface WrapperScanState {
  readonly stack: boolean[];
  depth: number;
  pos: number;
}

export default defineRule({
  meta: {
    type: "problem",
    docs: {
      description: "Use ISO-8601 UTC timestamps instead of SQLite `CURRENT_TIMESTAMP` or `datetime('now')`.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      sqliteDatetimeNow:
        "`datetime('now', ...)` (or zero-arg `datetime()`) produces a naive space-separated timestamp (`YYYY-MM-DD HH:MM:SS`) without `T` or `Z`, which breaks JavaScript UTC parsing, strict ISO-8601 validators, and lexicographical ordering against `new Date().toISOString()`. Use `strftime('%Y-%m-%dT%H:%M:%fZ', 'now')` in SQL (`DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))` in `CREATE TABLE` defaults) or bind `new Date().toISOString()`.",
      sqliteCurrentTimestamp:
        "`CURRENT_TIMESTAMP` in SQLite produces a naive space-separated timestamp (`YYYY-MM-DD HH:MM:SS`) without `T` or `Z`, which breaks JavaScript UTC parsing, strict ISO-8601 validators, and lexicographical ordering against `new Date().toISOString()`. Use `strftime('%Y-%m-%dT%H:%M:%fZ', 'now')` in SQL (`DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))` in `CREATE TABLE` defaults) or bind `new Date().toISOString()`.",
    },
  },
  createOnce(context) {
    let hasSqliteImport = false;
    let hasDrizzleSqliteImport = false;
    let hasNonSqliteImport = false;
    let hasSqlitePrepareChain = false;
    let hasSqliteTypeOrTable = false;
    let preparedVars = new Set<TsVariable>();
    let execReceivers = new Set<TsVariable>();
    let pending: PendingSql[] = [];

    const classifyModule = (specifier: string): void => {
      if (DRIZZLE_SQLITE_PACKAGES.has(specifier) || specifier.startsWith("drizzle-orm/sqlite-core/")) {
        hasDrizzleSqliteImport = true;
        hasSqliteImport = true;
      } else if (SQLITE_PACKAGES.has(specifier) || specifier.startsWith("@libsql/client/")) {
        hasSqliteImport = true;
      }
      if (NON_SQLITE_PACKAGES.has(specifier) || NON_SQLITE_PREFIXES.some((prefix) => specifier.startsWith(prefix))) {
        hasNonSqliteImport = true;
      }
    };

    const listener = createSqlListener((sql, node, original) => {
      if (!isNonSqlTaggedTemplate(node) && PREFILTER_RE.test(sql)) pending.push({ sql, node, original });
    });

    return {
      ...listener,
      before() {
        listener.before();
        hasSqliteImport = false;
        hasDrizzleSqliteImport = false;
        hasNonSqliteImport = false;
        hasSqlitePrepareChain = false;
        hasSqliteTypeOrTable = false;
        preparedVars = new Set();
        execReceivers = new Set();
        pending = [];
        const { text } = context.sourceCode;
        const path = { filename: context.filename, cwd: context.cwd };
        return PREFILTER_RE.test(text) && !isTestFile(path, ["fixtureTree"]) && !isGeneratedFile(path, text);
      },
      ImportDeclaration(node: ESTree.ImportDeclaration) {
        if (typeof node.source.value === "string") classifyModule(node.source.value);
      },
      ImportExpression(node: ESTree.ImportExpression) {
        const specifier = staticString(node.source);
        if (specifier !== null) classifyModule(specifier);
      },
      TSTypeReference(node: ESTree.TSTypeReference) {
        const name = typeReferenceName(node.typeName);
        if (name !== null && SQLITE_TYPES.has(name)) hasSqliteTypeOrTable = true;
      },
      CallExpression(node: ESTree.CallExpression) {
        const callee = unwrapExpression(node.callee);
        if (callee.type === "Identifier") {
          if (callee.name === "require" && node.arguments.length > 0) {
            const specifier = staticString(node.arguments[0]);
            if (specifier !== null) classifyModule(specifier);
          } else if (callee.name === "sqliteTable") {
            hasSqliteTypeOrTable = true;
          }
          return;
        }
        if (callee.type === "MemberExpression" && trackSqlitePrepareCall(node, callee, context.sourceCode, preparedVars, execReceivers)) {
          hasSqlitePrepareChain = true;
        }
      },
      "Program:exit"() {
        const hasPrepareExecVar = [...preparedVars].some((name) => execReceivers.has(name));
        const fileHasSqliteEvidence = hasSqliteImport || hasSqliteTypeOrTable || hasSqlitePrepareChain || hasPrepareExecVar;
        for (const item of pending) {
          const isDrizzleDefault = hasDrizzleSqliteImport && isDrizzleSqlDefault(item.node, item.sql);
          if (!isDrizzleDefault && !looksLikeSql(item.sql)) continue;
          const parens = indexParens(item.sql);
          const inlineSqlite =
            INLINE_SQLITE_RE.test(item.sql) || hasInlineDatetimeNow(item.sql, item.original, parens);
          const allowBareCurrentTimestamp =
            !hasNonSqliteImport && !NON_SQLITE_SQL_RE.test(item.sql) && (fileHasSqliteEvidence || inlineSqlite);
          const messageId = findViolation(item.sql, item.original, parens, allowBareCurrentTimestamp);
          if (messageId !== null) context.report({ node: item.node, messageId });
        }
      },
    };
  },
});

function typeReferenceName(node: ESTree.TSTypeName): string | null {
  switch (node.type) {
    case "Identifier":
      return node.name;
    case "TSQualifiedName":
      return node.right.name;
    case "ThisExpression":
      return null;
  }
}

function trackSqlitePrepareCall(
  node: ESTree.CallExpression,
  callee: ESTree.MemberExpression,
  sourceCode: { getScope(target: Node): Parameters<typeof findVariable>[0] },
  preparedVars: Set<TsVariable>,
  execReceivers: Set<TsVariable>,
): boolean {
  const prop = getPropertyName(callee);
  if (prop === "prepare") {
    const parent = parentOf(outerExpression(node));
    const id = parent?.type === "VariableDeclarator" && parent.id.type === "Identifier" ? parent.id : null;
    const variable = id === null ? null : findVariable(sourceCode.getScope(id), id.name);
    if (variable !== null) preparedVars.add(variable);
    return false;
  }
  if (prop === null || !SQLITE_EXEC_METHODS.has(prop)) return false;
  const receiver = unwrapExpression(callee.object);
  if (isPrepareCall(receiver)) return true;
  if (receiver.type === "Identifier") {
    const variable = findVariable(sourceCode.getScope(receiver), receiver.name);
    if (variable !== null) execReceivers.add(variable);
  }
  return false;
}

function isPrepareCall(node: Node): boolean {
  if (node.type !== "CallExpression") return false;
  const callee = unwrapExpression(node.callee);
  return callee.type === "MemberExpression" && getPropertyName(callee) === "prepare";
}

function isNonSqlTaggedTemplate(node: Node): boolean {
  if (node.type !== "TemplateLiteral") return false;
  const outer = outerExpression(node);
  const parent = parentOf(outer);
  if (parent?.type !== "TaggedTemplateExpression" || parent.quasi !== outer) return false;
  const tag = unwrapExpression(parent.tag);
  if (tag.type === "Identifier") return NON_SQL_TAGS.has(tag.name.toLowerCase());
  if (tag.type !== "MemberExpression") return false;
  const prop = getPropertyName(tag)?.toLowerCase();
  const obj = unwrapExpression(tag.object);
  const objName = obj.type === "Identifier" ? obj.name.toLowerCase() : null;
  return (prop !== undefined && NON_SQL_TAGS.has(prop)) || (objName !== null && NON_SQL_TAGS.has(objName));
}

function isDrizzleSqlDefault(node: Node, sql: string): boolean {
  if (!DRIZZLE_DEFAULT_SQL_RE.test(sql)) return false;
  const outer = outerExpression(node);
  const parent = parentOf(outer);
  if (node.type === "TemplateLiteral" && parent?.type === "TaggedTemplateExpression" && parent.quasi === outer) {
    return isSqlIdentifierOrProp(parent.tag);
  }
  if (parent?.type === "CallExpression" && parent.arguments[0] === outer) {
    const callee = unwrapExpression(parent.callee);
    return callee.type === "MemberExpression" && getPropertyName(callee) === "raw" && isSqlIdentifierOrProp(callee.object);
  }
  return false;
}

function isSqlIdentifierOrProp(node: Node): boolean {
  const unwrapped = unwrapExpression(node);
  return unwrapped.type === "Identifier"
    ? unwrapped.name === "sql"
    : unwrapped.type === "MemberExpression" && getPropertyName(unwrapped) === "sql";
}

function looksLikeSql(sql: string): boolean {
  return SQL_STATEMENT_RE.test(sql) || SQL_SELECT_RE.test(sql) || SQL_FRAGMENT_RE.test(sql) || SQL_COLUMN_DEFAULT_RE.test(sql);
}

function indexParens(sql: string): ParenIndex {
  const openForClose = new Map<number, number>();
  const closeForOpen = new Map<number, number>();
  const stack: number[] = [];
  for (let i = 0; i < sql.length; i += 1) {
    if (sql[i] === "(") stack.push(i);
    else if (sql[i] === ")" && stack.length > 0) {
      const open = stack.pop();
      if (open !== undefined) {
        openForClose.set(i, open);
        closeForOpen.set(open, i);
      }
    }
  }
  return { openForClose, closeForOpen };
}

function hasInlineDatetimeNow(sql: string, original: string, parens: ParenIndex): boolean {
  CANDIDATE_RE.lastIndex = 0;
  let match: RegExpExecArray | null;
  while ((match = CANDIDATE_RE.exec(sql)) !== null) {
    const token = match[0];
    if (!token.endsWith("(") || precededByDot(sql, match.index)) continue;
    const open = match.index + token.length - 1;
    const close = parens.closeForOpen.get(open);
    if (close !== undefined && isDatetimeNowOrZeroArg(original, open, close)) return true;
  }
  return false;
}

function findViolation(sql: string, original: string, parens: ParenIndex, allowBareCurrentTimestamp: boolean): MessageId | null {
  const wrappers: WrapperScanState = { stack: [], depth: 0, pos: 0 };
  CANDIDATE_RE.lastIndex = 0;
  let match: RegExpExecArray | null;
  while ((match = CANDIDATE_RE.exec(sql)) !== null) {
    const start = match.index;
    advanceWrapperState(sql, original, parens.closeForOpen, wrappers, start);
    if (wrappers.depth > 0 || precededByDot(sql, start)) continue;
    const token = match[0];
    if (token.endsWith("(")) {
      const openParen = start + token.length - 1;
      const closeParen = parens.closeForOpen.get(openParen);
      if (closeParen === undefined || !isDatetimeNowOrZeroArg(original, openParen, closeParen)) continue;
      if (!isComparedToDatetime(sql, start, closeParen + 1, parens)) return "sqliteDatetimeNow";
    } else if (
      allowBareCurrentTimestamp &&
      sql[skipWsRight(sql, start + token.length)] !== "(" &&
      !isComparedToDatetime(sql, start, start + token.length, parens)
    ) {
      return "sqliteCurrentTimestamp";
    }
  }
  return null;
}

function advanceWrapperState(
  sql: string,
  original: string,
  closeForOpen: ReadonlyMap<number, number>,
  state: WrapperScanState,
  limit: number,
): void {
  while (state.pos < limit) {
    const ch = sql[state.pos];
    if (ch === "(") {
      const isSafe = isSafeWrapperCall(sql, original, state.pos, closeForOpen.get(state.pos));
      state.stack.push(isSafe);
      if (isSafe) state.depth += 1;
    } else if (ch === ")" && state.stack.length > 0 && state.stack.pop() === true) {
      state.depth -= 1;
    }
    state.pos += 1;
  }
}

function isSafeWrapperCall(sql: string, original: string, open: number, close: number | undefined): boolean {
  const callee = wordBefore(sql, open);
  if (callee === null || precededByDot(sql, callee.start)) return false;
  const name = callee.word.toLowerCase();
  const prev = wordBefore(sql, callee.start);
  if (prev !== null && NON_CALL_PREDECESSORS.has(prev.word.toLowerCase())) return false;
  if (ALWAYS_SAFE_WRAPPERS.has(name)) return true;
  if (close === undefined) return false;
  if (name === "strftime") return isSafeStrftimeFormat(original, open, close);
  if (name === "replace") return isIsoReplaceCall(original, open, close);
  return (name === "substr" || name === "substring") && SUBSTR_DATE_TAIL_RE.test(original.slice(Math.max(open + 1, close - 32), close));
}

function isSafeStrftimeFormat(original: string, open: number, close: number): boolean {
  const start = skipWsAndComments(original, open + 1, close);
  const quote = original[start];
  if (quote !== "'" && quote !== '"') return true;
  const end = original.indexOf(quote, start + 1);
  if (end < 0 || end >= close) return true;
  const fmt = original.slice(start + 1, end);
  if (!STRFTIME_DATE_RE.test(fmt) || !STRFTIME_TIME_RE.test(fmt)) return true;
  return !UNSAFE_STRFTIME_FMT_RE.test(fmt) && STRFTIME_TZ_RE.test(fmt);
}

function isIsoReplaceCall(original: string, open: number, close: number): boolean {
  const tail = original.slice(Math.max(open + 1, close - 48), close);
  const after = original.slice(close + 1, close + 32);
  return REPLACE_ISO_TAIL_RE.test(tail) && CONCAT_Z_SUFFIX_RE.test(after);
}

function isDatetimeNowOrZeroArg(original: string, open: number, close: number): boolean {
  let i = skipWsAndComments(original, open + 1, close);
  if (i === close) return true;
  let parens = 0;
  while (i < close && original[i] === "(") {
    parens += 1;
    i = skipWsAndComments(original, i + 1, close);
  }
  const arg = original.slice(i, i + 5).toLowerCase();
  if (arg !== "'now'" && arg !== '"now"') return false;
  i = skipWsAndComments(original, i + 5, close);
  while (parens > 0) {
    if (i >= close || original[i] !== ")") return false;
    parens -= 1;
    i = skipWsAndComments(original, i + 1, close);
  }
  return i === close || original[i] === ",";
}

function isComparedToDatetime(sql: string, start: number, end: number, parens: ParenIndex): boolean {
  const rightStart = skipWsRight(sql, end);
  const rightOp = COMPARISON_OP_RE.exec(sql.slice(rightStart, rightStart + 2));
  if (rightOp !== null && isNormalizedDatetimeStartingAt(sql, rightStart + rightOp[0].length, parens.closeForOpen, 0)) {
    return true;
  }
  const leftOpEnd = skipWsLeft(sql, start);
  const leftOp = COMPARISON_OP_END_RE.exec(sql.slice(Math.max(0, leftOpEnd - 2), leftOpEnd));
  if (leftOp !== null && isNormalizedDatetimeEndingAt(sql, leftOpEnd - leftOp[0].length, parens, 0)) return true;
  return isInsideDatetimeBetween(sql, start, parens);
}

function isInsideDatetimeBetween(sql: string, start: number, parens: ParenIndex): boolean {
  const prev = wordBefore(sql, start);
  if (prev === null) return false;
  const lower = prev.word.toLowerCase();
  if (lower === "between") return isNormalizedSubjectBeforeBetween(sql, prev.start, parens);
  if (lower !== "and") return false;
  const betweenStart = findPrecedingBetween(sql, prev.start);
  return betweenStart !== null && isNormalizedSubjectBeforeBetween(sql, betweenStart, parens);
}

function findPrecedingBetween(sql: string, from: number): number | null {
  let i = from;
  let depth = 0;
  const minPos = Math.max(0, from - 160);
  while (i > minPos) {
    const ch = sql[i - 1];
    if (ch === ";" || (ch === "(" && depth === 0)) return null;
    if (ch === ")" || ch === "(") { depth += ch === ")" ? 1 : -1; i -= 1; continue; }
    const word = depth === 0 && /[A-Za-z0-9_]/u.test(ch ?? "") ? wordBefore(sql, i) : null;
    if (word === null) { i -= 1; continue; }
    const w = word.word.toLowerCase();
    if (w === "between") return word.start;
    if (BETWEEN_STOP_WORDS.has(w)) return null;
    i = word.start;
  }
  return null;
}

function isNormalizedSubjectBeforeBetween(sql: string, betweenStart: number, parens: ParenIndex): boolean {
  const before = wordBefore(sql, betweenStart);
  const subjectEnd = before?.word.toLowerCase() === "not" ? before.start : betweenStart;
  return isNormalizedDatetimeEndingAt(sql, subjectEnd, parens, 0);
}

function isNormalizedDatetimeEndingAt(sql: string, pos: number, parens: ParenIndex, depth: number): boolean {
  if (depth > 4) return false;
  const end = skipWsLeft(sql, pos);
  if (end <= 0 || sql[end - 1] !== ")") return false;
  const open = parens.openForClose.get(end - 1);
  if (open === undefined) return false;
  const callee = wordBefore(sql, open);
  const fn = callee === null || precededByDot(sql, callee.start) ? null : callee.word.toLowerCase();
  if (fn === "datetime") return true;
  if (fn === "coalesce" || fn === "ifnull") return areNormalizedDatetimeArgs(sql, open, end - 1, parens.closeForOpen, depth + 1);
  return (fn === null || GROUPING_PAREN_WORDS.has(fn)) && isNormalizedDatetimeEndingAt(sql, end - 1, parens, depth + 1);
}

function isNormalizedDatetimeStartingAt(sql: string, pos: number, closeForOpen: ReadonlyMap<number, number>, depth: number): boolean {
  if (depth > 4) return false;
  let i = skipWsRight(sql, pos);
  while (sql[i] === "(") i = skipWsRight(sql, i + 1);
  const word = wordAt(sql, i);
  if (word === null) return false;
  const lower = word.toLowerCase();
  const open = skipWsRight(sql, i + word.length);
  const close = sql[open] === "(" ? closeForOpen.get(open) : undefined;
  if (close === undefined) return false;
  const afterClose = skipWsRight(sql, close + 1);
  if (sql.slice(afterClose, afterClose + 2) === "||") return false;
  if (lower === "datetime") return true;
  return (lower === "coalesce" || lower === "ifnull") && areNormalizedDatetimeArgs(sql, open, close, closeForOpen, depth + 1);
}

function areNormalizedDatetimeArgs(
  sql: string,
  open: number,
  close: number,
  closeForOpen: ReadonlyMap<number, number>,
  depth: number,
): boolean {
  let segStart = open + 1;
  let sawDatetime = false;
  for (let i = open + 1; i <= close; i += 1) {
    if (i < close && sql[i] === "(") {
      const innerClose = closeForOpen.get(i);
      if (innerClose === undefined || innerClose >= close) return false;
      i = innerClose;
      continue;
    }
    if (i < close && sql[i] !== ",") continue;
    const result = classifyCoalesceArg(sql, segStart, i, closeForOpen, depth);
    if (result === "invalid") return false;
    if (result === "datetime") sawDatetime = true;
    segStart = i + 1;
  }
  return sawDatetime;
}

function classifyCoalesceArg(
  sql: string,
  segStart: number,
  segEnd: number,
  closeForOpen: ReadonlyMap<number, number>,
  depth: number,
): "datetime" | "invalid" | "null" {
  let s = skipWsRight(sql, segStart);
  let e = skipWsLeft(sql, segEnd);
  while (s < e && sql[s] === "(" && closeForOpen.get(s) === e - 1) {
    s = skipWsRight(sql, s + 1);
    e = skipWsLeft(sql, e - 1);
  }
  if (s >= e) return "invalid";
  const upper = sql.slice(s, e).toUpperCase();
  if (upper === "NULL") return "null";
  const word = wordAt(sql, s);
  if (word === null) return "invalid";
  const lower = word.toLowerCase();
  const open = skipWsRight(sql, s + word.length);
  if (sql[open] !== "(" || closeForOpen.get(open) !== e - 1) return "invalid";
  if (lower === "datetime") return "datetime";
  return (lower === "coalesce" || lower === "ifnull") && depth <= 4 &&
    areNormalizedDatetimeArgs(sql, open, e - 1, closeForOpen, depth + 1)
    ? "datetime"
    : "invalid";
}

function skipWsAndComments(text: string, pos: number, end: number): number {
  let i = pos;
  while (i < end) {
    const ch = text[i];
    if (/\s/u.test(ch ?? "")) { i += 1; continue; }
    if (ch === "-" && text[i + 1] === "-") {
      i += 2;
      while (i < end && text[i] !== "\n" && text[i] !== "\r") i += 1;
      continue;
    }
    if (ch === "/" && text[i + 1] === "*") {
      i += 2;
      while (i + 1 < end && !(text[i] === "*" && text[i + 1] === "/")) i += 1;
      i = Math.min(end, i + 2);
      continue;
    }
    break;
  }
  return i;
}

function wordAt(text: string, pos: number): string | null {
  let end = pos;
  while (end < text.length && /[A-Za-z0-9_]/u.test(text[end] ?? "")) end += 1;
  return end > pos ? text.slice(pos, end) : null;
}

function wordBefore(text: string, pos: number): { readonly word: string; readonly start: number } | null {
  const end = skipWsLeft(text, pos);
  let start = end;
  while (start > 0 && /[A-Za-z0-9_]/u.test(text[start - 1] ?? "")) start -= 1;
  return start < end ? { word: text.slice(start, end), start } : null;
}

function precededByDot(text: string, pos: number): boolean {
  const i = skipWsLeft(text, pos);
  return i > 0 && text[i - 1] === ".";
}

function skipWsLeft(text: string, pos: number): number {
  let i = pos;
  while (i > 0 && /\s/u.test(text[i - 1] ?? "")) i -= 1;
  return i;
}

function skipWsRight(text: string, pos: number): number {
  let i = pos;
  while (i < text.length && /\s/u.test(text[i] ?? "")) i += 1;
  return i;
}
