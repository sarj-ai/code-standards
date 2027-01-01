/**
 * @fileoverview no-default-in-sql-coalesce — report a SQL UPDATE or upsert COALESCE/IFNULL
 * whose incoming argument is provably non-null, making the keep-stored-value branch dead.
 */

import { defineRule, type ESTree, type Identifier, type Node, type SourceCode, type TsVariable } from "../types.js";
import { outerExpression, parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { createSqlListener } from "../utils/sql.js";
import { enclosingFunction, stableValueBinding } from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName, scopedStaticString, staticString } from "../utils/static-string.js";

const NAME = "no-default-in-sql-coalesce";
const PREFILTER_FN = /\b(?:COALESCE|IFNULL)\s*\(/iu;
const PREFILTER_CLAUSE = /\b(?:UPDATE|SET)\b/iu;

const TEMPLATE_SLOT_OPEN = "\uE000";
const TEMPLATE_SLOT_CLOSE = "\uE001";
const DYNAMIC_SQL_MARKER = "\uE002";

const NON_SQL_CALLEES: ReadonlySet<string> = new Set([
  "add", "assert", "concat", "debug", "deepEqual", "deepStrictEqual", "describe", "endsWith",
  "equal", "error", "expect", "fatal", "format", "includes", "indexOf", "info", "it", "join",
  "log", "match", "matchAll", "notEqual", "push", "replace", "replaceAll", "set", "split",
  "sprintf", "startsWith", "strictEqual", "t", "test", "trace", "translate", "unshift", "warn",
]);

const NON_SQL_TAGS: ReadonlySet<string> = new Set(["css", "dedent", "gql", "graphql", "html", "md", "outdent", "regex"]);
const ARRAY_PARAM_METHODS: ReadonlySet<string> = new Set(["exec", "execute", "query"]);
const BIND_DIRECT_METHODS: ReadonlySet<string> = new Set(["all", "first", "get", "raw", "run"]);

const NON_NULL_GLOBALS: ReadonlySet<string> = new Set([
  "atob", "BigInt", "Boolean", "btoa", "decodeURI", "decodeURIComponent",
  "encodeURI", "encodeURIComponent", "Number", "parseFloat", "parseInt", "String",
]);

const NON_NULL_STATIC_METHODS: Readonly<Record<string, ReadonlySet<string>>> = {
  Array: new Set(["from", "isArray", "of"]),
  crypto: new Set(["randomUUID"]),
  Date: new Set(["now", "parse", "UTC"]),
  Number: new Set(["isFinite", "isInteger", "isNaN", "isSafeInteger", "parseFloat", "parseInt"]),
  Object: new Set(["assign", "entries", "fromEntries", "keys", "values"]),
};

const OBJECT_RETURN_STATIC_METHODS: ReadonlySet<string> = new Set(["assign", "fromEntries"]);
const JSON_SAFE_CONSTRUCTORS: ReadonlySet<string> = new Set([
  "Array", "Date", "Map", "Number", "Object", "RegExp", "Set", "String", "URL", "URLSearchParams",
]);

const ARRAY_PRODUCING_METHODS: ReadonlySet<string> = new Set([
  "concat", "entries", "filter", "flat", "flatMap", "from", "keys", "map", "of", "slice", "toReversed", "toSorted", "values",
]);

const UNAMBIGUOUS_INSTANCE_METHODS: ReadonlySet<string> = new Set([
  "endsWith", "padEnd", "padStart", "startsWith", "substr", "substring",
  "toDateString", "toExponential", "toFixed", "toISOString", "toLocaleDateString",
  "toLocaleTimeString", "toLowerCase", "toPrecision", "toTimeString", "toUpperCase",
  "toUTCString", "trim", "trimEnd", "trimStart",
]);

const RECEIVER_CHECKED_METHODS: ReadonlySet<string> = new Set([
  "includes", "join", "normalize", "repeat", "replace", "replaceAll", "slice", "split", "toLocaleString", "toString",
]);

const JSON_ARRAY_METHODS: ReadonlySet<string> = new Set([
  "concat", "filter", "flat", "flatMap", "map", "slice", "toReversed", "toSorted",
]);

const BUILTIN_TYPE_NAMES: ReadonlySet<string> = new Set(["Array", "Date", "ReadonlyArray"]);
const SQL_NON_NULL_ZERO_ARG_FNS: ReadonlySet<string> = new Set([
  "CURRENT_DATE", "CURRENT_TIME", "CURRENT_TIMESTAMP", "NOW", "RANDOM", "RANDOMBLOB", "UUID",
]);
const SQL_NON_NULL_DATETIME_FNS: ReadonlySet<string> = new Set(["DATE", "DATETIME", "JULIANDAY", "STRFTIME", "TIME", "UNIXEPOCH"]);
const SET_STOP_KEYWORDS: ReadonlySet<string> = new Set(["FROM", "LIMIT", "ORDER", "RETURNING", "WHERE"]);
const INSERT_TABLE_STOPS: ReadonlySet<string> = new Set(["DEFAULT", "SELECT", "SET", "VALUES"]);
const UPDATE_TABLE_STOPS: ReadonlySet<string> = new Set(["SET"]);

type TokenKind = "dynamic" | "named_param" | "number" | "param" | "punct" | "string" | "template_param" | "word";

interface SqlToken {
  readonly kind: TokenKind;
  readonly text: string;
  readonly upper: string;
  readonly paramIndex: number;
  readonly sawDynamicBefore: boolean;
}

interface SqlSource {
  readonly text: string;
  readonly templateArgs: readonly ESTree.Expression[] | null;
  readonly root: Node;
}

type IncomingRef =
  | { readonly kind: "excluded"; readonly column: string }
  | { readonly kind: "param"; readonly token: SqlToken }
  | { readonly kind: "sql_expr"; readonly tokens: readonly SqlToken[] };

interface CoalesceCandidate {
  readonly column: string;
  readonly fn: string;
  readonly incoming: IncomingRef;
  readonly insertMap: ReadonlyMap<string, readonly SqlToken[]> | null;
  readonly whenGuards: readonly (readonly SqlToken[])[];
}

interface BoundCallSites {
  readonly argSets: readonly (readonly ESTree.Expression[])[];
  readonly executed: boolean;
}

interface TokenScanResult {
  readonly token: SqlToken;
  readonly end: number;
  readonly nextPos: number;
}

export default defineRule({
  meta: {
    type: "problem",
    docs: {
      description: "Do not bind a non-null default into a SQL COALESCE that should keep the stored column",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      noDefaultInSqlCoalesce:
        "`{{column}}` uses {{fn}} to keep the stored value when absent, but the incoming value is always non-null so the keep branch is dead and overwrites stored data with the default. Bind `null` when the value is absent (use a column `DEFAULT` or apply the default at read time), guard a `NOT NULL` sentinel with `CASE`/`NULLIF`, or remove {{fn}} if overwriting is intended.",
    },
  },
  createOnce(context) {
    let reported = new Set<string>();
    const listener = createSqlListener((_masked, node) => {
      const source = context.sourceCode;
      const sqlSource = extractSqlSource(node, source);
      if (sqlSource === null || !PREFILTER_FN.test(sqlSource.text) || !PREFILTER_CLAUSE.test(sqlSource.text)) return;
      const tokens = tokenizeSql(sqlSource.text);
      const candidates = findCoalesceCandidates(tokens);
      if (candidates.length === 0) return;
      const requiredParams = requiredParamCount(tokens);
      const sites: BoundCallSites = sqlSource.templateArgs !== null
        ? { argSets: [sqlSource.templateArgs], executed: true }
        : findBoundArgSets(sqlSource.root, source, requiredParams);
      checkCandidates(candidates, sites, sqlSource.root, source, (reportNode, column, fn) => {
        const key = `${reportNode.range[0]}:${reportNode.range[1]}:${column.toLowerCase()}`;
        if (reported.has(key)) return;
        reported.add(key);
        context.report({ node: reportNode, messageId: "noDefaultInSqlCoalesce", data: { column, fn } });
      });
    });

    return {
      ...listener,
      before() {
        const source = context.sourceCode;
        const file = { filename: context.filename, cwd: context.cwd };
        listener.before();
        reported = new Set();
        return PREFILTER_FN.test(source.text) &&
          PREFILTER_CLAUSE.test(source.text) &&
          !isTestFile(file) &&
          !isGeneratedFile(file, source.text);
      },
    };
  },
});

function extractSqlSource(node: Node, source: SourceCode): SqlSource | null {
  const unwrapped = unwrapExpression(node);
  if (unwrapped.type === "TemplateLiteral") return extractTemplateSql(unwrapped, source);
  if (unwrapped.type === "ArrayExpression") {
    const joinCall = joinedArrayCall(unwrapped);
    const text = assembleStaticSql(unwrapped, source);
    return text === null || joinCall === null ? null : { text, templateArgs: null, root: joinCall };
  }
  const text = assembleStaticSql(unwrapped, source);
  return text === null ? null : { text, templateArgs: null, root: unwrapped };
}

function extractTemplateSql(node: ESTree.TemplateLiteral, source: SourceCode): SqlSource | null {
  const outer = outerExpression(node);
  const parent = parentOf(outer);
  if (parent?.type === "TaggedTemplateExpression" && parent.quasi === outer) {
    if (isNonSqlTag(parent.tag)) return null;
    if (node.expressions.length === 0 || isStringRawTag(parent.tag)) {
      return { text: assembleTemplateText(node, source), templateArgs: null, root: parent };
    }
    const parts: string[] = [];
    for (let i = 0; i < node.quasis.length; i += 1) {
      parts.push(node.quasis[i]?.value.cooked ?? node.quasis[i]?.value.raw ?? "");
      if (i < node.expressions.length) parts.push(`${TEMPLATE_SLOT_OPEN}${i}${TEMPLATE_SLOT_CLOSE}`);
    }
    return { text: parts.join(""), templateArgs: node.expressions, root: parent };
  }
  return { text: assembleTemplateText(node, source), templateArgs: null, root: node };
}

function isNonSqlTag(tag: Node): boolean {
  const node = unwrapExpression(tag);
  return node.type === "Identifier" && NON_SQL_TAGS.has(node.name);
}

function isStringRawTag(tag: Node): boolean {
  const node = unwrapExpression(tag);
  return node.type === "MemberExpression" && !node.computed &&
    node.object.type === "Identifier" && node.object.name === "String" &&
    node.property.type === "Identifier" && node.property.name === "raw";
}

function assembleStaticSql(node: Node, source: SourceCode): string | null {
  const unwrapped = unwrapExpression(node);
  if (unwrapped.type === "Literal") return typeof unwrapped.value === "string" ? unwrapped.value : null;
  if (unwrapped.type === "TemplateLiteral") return assembleTemplateText(unwrapped, source);
  if (unwrapped.type === "BinaryExpression" && unwrapped.operator === "+") {
    const left = assembleStaticSql(unwrapped.left, source);
    const right = assembleStaticSql(unwrapped.right, source);
    return left !== null && right !== null ? left + right : null;
  }
  return unwrapped.type === "ArrayExpression" ? assembleArraySql(unwrapped, source) : null;
}

function assembleTemplateText(node: ESTree.TemplateLiteral, source: SourceCode): string {
  const parts: string[] = [];
  for (let i = 0; i < node.quasis.length; i += 1) {
    parts.push(node.quasis[i]?.value.cooked ?? node.quasis[i]?.value.raw ?? "");
    const expr = node.expressions[i];
    if (expr !== undefined) parts.push(scopedStaticString(expr, source) ?? DYNAMIC_SQL_MARKER);
  }
  return parts.join("");
}

function assembleArraySql(node: ESTree.ArrayExpression, source: SourceCode): string | null {
  const join = joinedArrayCall(node);
  const sep = join === null ? null
    : join.arguments.length === 0 ? ","
    : join.arguments.length === 1 ? staticString(join.arguments[0])
    : null;
  if (sep === null) return null;
  const parts: string[] = [];
  for (const el of node.elements) {
    const part = el === null || el.type === "SpreadElement" ? null : assembleStaticSql(el, source);
    if (part === null) return null;
    parts.push(part);
  }
  return parts.length > 0 ? parts.join(sep) : null;
}

function joinedArrayCall(node: ESTree.ArrayExpression): ESTree.CallExpression | null {
  const value = outerExpression(node);
  const parent = parentOf(value);
  if (parent?.type !== "MemberExpression" || parent.object !== value || getPropertyName(parent) !== "join") return null;
  const callee = outerExpression(parent);
  const call = parentOf(callee);
  return call?.type === "CallExpression" && call.callee === callee ? call : null;
}

function tokenizeSql(text: string): SqlToken[] {
  const tokens: SqlToken[] = [];
  let i = 0;
  let nextPos = 1;
  let sawDynamic = false;
  while (i < text.length) {
    const ch = text[i] ?? "";
    if (/\s/u.test(ch)) { i += 1; continue; }
    const commentEnd = skipSqlComment(text, i);
    if (commentEnd !== null) { i = commentEnd; continue; }
    if (ch === DYNAMIC_SQL_MARKER) {
      sawDynamic = true;
      tokens.push({ kind: "dynamic", text: ch, upper: "", paramIndex: -1, sawDynamicBefore: true });
      i += 1;
      continue;
    }
    if (ch === TEMPLATE_SLOT_OPEN) {
      const close = text.indexOf(TEMPLATE_SLOT_CLOSE, i + 1);
      const idx = close < 0 ? -1 : parsePositiveInt(text.slice(i + 1, close), 0);
      if (close < 0 || idx === null) break;
      tokens.push({ kind: "template_param", text: "${}", upper: "", paramIndex: idx, sawDynamicBefore: sawDynamic });
      i = close + 1;
      continue;
    }
    const next = readNextToken(text, i, nextPos, sawDynamic);
    const prev = tokens[tokens.length - 1];
    // Qualified member tokens (`t.case`, `t.order`, `t.where`) are column names, never SQL keywords.
    const token = prev?.kind === "punct" && prev.text === "." && next.token.kind === "word"
      ? { ...next.token, upper: "" }
      : next.token;
    tokens.push(token);
    nextPos = next.nextPos;
    i = next.end;
  }
  return tokens;
}

function skipSqlComment(text: string, start: number): number | null {
  if (text[start] === "-" && text[start + 1] === "-") {
    let i = start + 2;
    while (i < text.length && text[i] !== "\n" && text[i] !== "\r") i += 1;
    return i;
  }
  return text[start] === "/" && text[start + 1] === "*" ? skipBlockComment(text, start) : null;
}

function skipBlockComment(text: string, start: number): number {
  let i = start + 2;
  let depth = 1;
  while (i < text.length && depth > 0) {
    if (text[i] === "/" && text[i + 1] === "*") { depth += 1; i += 2; }
    else if (text[i] === "*" && text[i + 1] === "/") { depth -= 1; i += 2; }
    else { i += 1; }
  }
  return i;
}

function readNextToken(text: string, start: number, nextPos: number, sawDynamic: boolean): TokenScanResult {
  const ch = text[start] ?? "";
  if (ch === "'") return readQuotedToken(text, start, "'", "string", nextPos, sawDynamic);
  if (ch === '"' || ch === "`") return readQuotedToken(text, start, ch, "word", nextPos, sawDynamic);
  if (ch === "?") return readQuestionParam(text, start, nextPos, sawDynamic);
  if (ch === "$") return readDollarToken(text, start, nextPos, sawDynamic);
  return readWordOrNumberOrPunct(text, start, nextPos, sawDynamic);
}

function readQuotedToken(
  text: string,
  start: number,
  quote: string,
  kind: "string" | "word",
  nextPos: number,
  sawDynamic: boolean,
): TokenScanResult {
  const allowBackslash = quote === "'" && /[Ee]/u.test(text[start - 1] ?? "") && !/[\w$]/u.test(text[start - 2] ?? "");
  let i = start + 1;
  const chars: string[] = [];
  while (i < text.length) {
    const ch = text[i] ?? "";
    if (allowBackslash && ch === "\\" && i + 1 < text.length) { chars.push(text[i + 1] ?? ""); i += 2; continue; }
    if (ch === quote) {
      if (text[i + 1] === quote) { chars.push(quote); i += 2; continue; }
      i += 1;
      break;
    }
    chars.push(ch);
    i += 1;
  }
  // Quoted identifiers leave `upper` empty so `"case"` / `"order"` never match SQL keywords.
  return { token: { kind, text: chars.join(""), upper: "", paramIndex: -1, sawDynamicBefore: sawDynamic }, end: i, nextPos };
}

function readQuestionParam(text: string, start: number, nextPos: number, sawDynamic: boolean): TokenScanResult {
  const match = /^\?(\d+)\b/u.exec(text.slice(start));
  const num = match?.[1] === undefined ? null : parsePositiveInt(match[1], 1);
  if (match !== null && num !== null) {
    return {
      token: { kind: "param", text: match[0], upper: "", paramIndex: num - 1, sawDynamicBefore: sawDynamic },
      end: start + match[0].length,
      nextPos: Math.max(nextPos, num + 1),
    };
  }
  return {
    token: { kind: "param", text: "?", upper: "", paramIndex: nextPos - 1, sawDynamicBefore: sawDynamic },
    end: start + 1,
    nextPos: nextPos + 1,
  };
}

function readDollarToken(text: string, start: number, nextPos: number, sawDynamic: boolean): TokenScanResult {
  const slice = text.slice(start);
  const tagMatch = /^\$(?:[A-Za-z_]\w*)?\$/u.exec(slice);
  if (tagMatch !== null) {
    const delim = tagMatch[0];
    const close = text.indexOf(delim, start + delim.length);
    return {
      token: { kind: "string", text: "", upper: "", paramIndex: -1, sawDynamicBefore: sawDynamic },
      end: close < 0 ? text.length : close + delim.length,
      nextPos,
    };
  }
  const numMatch = /^\$(\d+)\b/u.exec(slice);
  const num = numMatch?.[1] === undefined ? null : parsePositiveInt(numMatch[1], 1);
  if (numMatch !== null && num !== null) {
    return {
      token: { kind: "param", text: numMatch[0], upper: "", paramIndex: num - 1, sawDynamicBefore: sawDynamic },
      end: start + numMatch[0].length,
      nextPos,
    };
  }
  const named = /^\$[A-Za-z_]\w*/u.exec(slice);
  if (named !== null) {
    return { token: { kind: "named_param", text: named[0], upper: "", paramIndex: -1, sawDynamicBefore: sawDynamic }, end: start + named[0].length, nextPos };
  }
  return { token: { kind: "punct", text: "$", upper: "", paramIndex: -1, sawDynamicBefore: sawDynamic }, end: start + 1, nextPos };
}

function readWordOrNumberOrPunct(text: string, start: number, nextPos: number, sawDynamic: boolean): TokenScanResult {
  const ch = text[start] ?? "";
  const slice = text.slice(start);
  if ((ch === ":" && text[start + 1] !== ":" && text[start - 1] !== ":") || ch === "@") {
    const match = /^[:@][A-Za-z_]\w*/u.exec(slice);
    if (match !== null) {
      return { token: { kind: "named_param", text: match[0], upper: "", paramIndex: -1, sawDynamicBefore: sawDynamic }, end: start + match[0].length, nextPos };
    }
  }
  if (/\d/u.test(ch)) {
    const raw = /^\d+(?:\.\d+)?/u.exec(slice)?.[0] ?? ch;
    return { token: { kind: "number", text: raw, upper: "", paramIndex: -1, sawDynamicBefore: sawDynamic }, end: start + raw.length, nextPos };
  }
  if (/[A-Za-z_]/u.test(ch)) {
    const raw = /^[A-Za-z_][\w$]*/u.exec(slice)?.[0] ?? ch;
    return { token: { kind: "word", text: raw, upper: raw.toUpperCase(), paramIndex: -1, sawDynamicBefore: sawDynamic }, end: start + raw.length, nextPos };
  }
  const two = text.slice(start, start + 2);
  const punct = /^(?:::|!=|<>|<=|>=|\|\|)$/u.test(two) ? two : ch;
  return { token: { kind: "punct", text: punct, upper: "", paramIndex: -1, sawDynamicBefore: sawDynamic }, end: start + punct.length, nextPos };
}

function parsePositiveInt(raw: string, min: number): number | null {
  const parsed = Number.parseInt(raw, 10);
  return Number.isSafeInteger(parsed) && parsed >= min ? parsed : null;
}

function requiredParamCount(tokens: readonly SqlToken[]): number {
  let maxIndex = -1;
  for (const tok of tokens) {
    if (tok.kind === "param" && tok.paramIndex > maxIndex) maxIndex = tok.paramIndex;
  }
  return maxIndex + 1;
}

function findCoalesceCandidates(tokens: readonly SqlToken[]): CoalesceCandidate[] {
  const candidates: CoalesceCandidate[] = [];
  for (const stmt of splitStatements(tokens)) {
    collectStatementCandidates(stmt, candidates);
  }
  return candidates;
}

function splitStatements(tokens: readonly SqlToken[]): SqlToken[][] {
  const statements: SqlToken[][] = [];
  let current: SqlToken[] = [];
  let depth = 0;
  for (const tok of tokens) {
    if (tok.kind === "punct" && tok.text === "(") depth += 1;
    else if (tok.kind === "punct" && tok.text === ")" && depth > 0) depth -= 1;
    if (depth === 0 && tok.kind === "punct" && tok.text === ";") {
      if (current.length > 0) statements.push(current);
      current = [];
      continue;
    }
    current.push(tok);
  }
  if (current.length > 0) statements.push(current);
  return statements;
}

function collectStatementCandidates(stmt: readonly SqlToken[], out: CoalesceCandidate[]): void {
  let depth = 0;
  for (let i = 0; i < stmt.length; i += 1) {
    const tok = stmt[i];
    if (tok === undefined) continue;
    const cteClose = depth === 0 && tok.text === "(" ? cteBodyClose(stmt, i) : null;
    if (cteClose !== null) {
      collectStatementCandidates(stmt.slice(i + 1, cteClose), out);
      i = cteClose;
      continue;
    }
    if (tok.text === "(") { depth += 1; continue; }
    if (tok.text === ")") { depth = Math.max(0, depth - 1); continue; }
    if (depth !== 0 || tok.kind !== "word") continue;
    if (tok.upper === "INSERT") { parseInsertUpsert(stmt, i, out); return; }
    if (tok.upper === "UPDATE" && !isNonStandaloneUpdate(stmt[i - 1]?.upper)) {
      parseStandaloneUpdate(stmt, i, out);
      return;
    }
  }
}

function cteBodyClose(stmt: readonly SqlToken[], openIndex: number): number | null {
  return isCteBodyStart(stmt, openIndex) ? findMatchingParen(stmt, openIndex) : null;
}

function isNonStandaloneUpdate(prevUpper: string | undefined): boolean {
  return prevUpper === "FOR" || prevUpper === "KEY" || prevUpper === "DO";
}

function isCteBodyStart(stmt: readonly SqlToken[], openIndex: number): boolean {
  const prev = stmt[openIndex - 1]?.upper;
  if (prev === "AS") return true;
  if (prev === "MATERIALIZED") {
    return stmt[openIndex - 2]?.upper === "AS" ||
      (stmt[openIndex - 2]?.upper === "NOT" && stmt[openIndex - 3]?.upper === "AS");
  }
  return false;
}

function parseInsertUpsert(stmt: readonly SqlToken[], start: number, out: CoalesceCandidate[]): void {
  let idx = start + 1;
  if (stmt[idx]?.upper === "OR") idx += 2;
  if (stmt[idx]?.upper === "IGNORE") idx += 1;
  if (stmt[idx]?.upper === "INTO") idx += 1;
  const target = readTableTarget(stmt, idx, INSERT_TABLE_STOPS);
  if (target === null) return;
  const insertResult = readInsertValuesMap(stmt, target.next);
  const setStart = findUpsertSetStart(stmt, insertResult.next);
  if (setStart !== null) collectSetCandidates(stmt, setStart, target.table, target.alias, insertResult.map, out);
}

function parseStandaloneUpdate(stmt: readonly SqlToken[], start: number, out: CoalesceCandidate[]): void {
  let idx = start + 1;
  if (stmt[idx]?.upper === "OR") idx += 2;
  if (stmt[idx]?.upper === "ONLY") idx += 1;
  const target = readTableTarget(stmt, idx, UPDATE_TABLE_STOPS);
  if (target !== null && stmt[target.next]?.upper === "SET") {
    collectSetCandidates(stmt, target.next + 1, target.table, target.alias, null, out);
  }
}

function readTableTarget(
  stmt: readonly SqlToken[],
  start: number,
  stopWords: ReadonlySet<string>,
): { readonly table: string; readonly alias: string | null; readonly next: number } | null {
  let idx = start;
  const first = stmt[idx];
  if (first?.kind !== "word") return null;
  let table = first.text.toLowerCase();
  idx += 1;
  while (stmt[idx]?.kind === "punct" && stmt[idx]?.text === ".") {
    const nextWord = stmt[idx + 1];
    if (nextWord?.kind !== "word") break;
    table = nextWord.text.toLowerCase();
    idx += 2;
  }
  const maybeAs = stmt[idx];
  const afterAs = stmt[idx + 1];
  if (maybeAs?.upper === "AS" && afterAs?.kind === "word") {
    return { table, alias: afterAs.text.toLowerCase(), next: idx + 2 };
  }
  if (maybeAs?.kind === "word" && !stopWords.has(maybeAs.upper)) {
    return { table, alias: maybeAs.text.toLowerCase(), next: idx + 1 };
  }
  return { table, alias: null, next: idx };
}

function readInsertValuesMap(
  stmt: readonly SqlToken[],
  start: number,
): { readonly map: Map<string, readonly SqlToken[]> | null; readonly next: number } {
  const colClose = stmt[start]?.text === "(" ? findMatchingParen(stmt, start) : null;
  if (colClose === null) return { map: null, next: start };
  const columns = extractSimpleColumnNames(splitTopLevelCommas(stmt.slice(start + 1, colClose)));
  const valuesIdx = colClose + 1;
  const valOpen = valuesIdx + 1;
  const valClose = columns !== null && stmt[valuesIdx]?.upper === "VALUES" && stmt[valOpen]?.text === "("
    ? findMatchingParen(stmt, valOpen)
    : null;
  if (columns === null || valClose === null) return { map: null, next: valuesIdx };
  const valSlice = stmt.slice(valOpen + 1, valClose);
  const valItems = splitTopLevelCommas(valSlice);
  if (stmt[valClose + 1]?.text === "," || valSlice.some((tok) => tok.kind === "dynamic") || valItems.length !== columns.length) {
    return { map: null, next: valClose + 1 };
  }
  const map = new Map<string, readonly SqlToken[]>();
  for (let i = 0; i < columns.length; i += 1) {
    const col = columns[i];
    const val = valItems[i];
    if (col !== undefined && val !== undefined) map.set(col, val);
  }
  return { map, next: valClose + 1 };
}

function extractSimpleColumnNames(items: readonly (readonly SqlToken[])[]): string[] | null {
  const names: string[] = [];
  for (const item of items) {
    const only = item[0];
    if (item.length !== 1 || only?.kind !== "word") return null;
    names.push(only.text.toLowerCase());
  }
  return names;
}

function findUpsertSetStart(stmt: readonly SqlToken[], start: number): number | null {
  let depth = 0;
  for (let i = start; i < stmt.length; i += 1) {
    const tok = stmt[i];
    if (tok === undefined) continue;
    if (tok.kind === "punct" && tok.text === "(") { depth += 1; continue; }
    if (tok.kind === "punct" && tok.text === ")") { depth = Math.max(0, depth - 1); continue; }
    if (depth !== 0 || tok.kind !== "word") continue;
    const isDoUpdate = tok.upper === "DO" && stmt[i + 1]?.upper === "UPDATE" && stmt[i + 2]?.upper === "SET";
    const isDupKey = tok.upper === "DUPLICATE" && stmt[i + 1]?.upper === "KEY" && stmt[i + 2]?.upper === "UPDATE";
    if (isDoUpdate || isDupKey) return i + 3;
  }
  return null;
}

function collectSetCandidates(
  stmt: readonly SqlToken[],
  setStart: number,
  table: string,
  alias: string | null,
  insertMap: ReadonlyMap<string, readonly SqlToken[]> | null,
  out: CoalesceCandidate[],
): void {
  for (const assignment of splitTopLevelCommas(sliceSetClause(stmt, setStart))) {
    const eqIndex = findTopLevelEquals(assignment);
    const column = eqIndex > 0 ? readAssignedColumnName(assignment.slice(0, eqIndex)) : null;
    if (column !== null) findCoalesceInRhs(assignment.slice(eqIndex + 1), column, table, alias, insertMap, out);
  }
}

function sliceSetClause(stmt: readonly SqlToken[], start: number): SqlToken[] {
  let depth = 0;
  let caseDepth = 0;
  for (let i = start; i < stmt.length; i += 1) {
    const tok = stmt[i];
    if (tok === undefined) continue;
    if (tok.kind === "punct" && tok.text === "(") depth += 1;
    else if (tok.kind === "punct" && tok.text === ")") depth = Math.max(0, depth - 1);
    else if (depth === 0 && tok.kind === "word") {
      if (tok.upper === "CASE") caseDepth += 1;
      else if (tok.upper === "END") caseDepth = Math.max(0, caseDepth - 1);
      else if (caseDepth === 0 && SET_STOP_KEYWORDS.has(tok.upper)) return stmt.slice(start, i);
    }
  }
  return stmt.slice(start);
}

function findTopLevelEquals(tokens: readonly SqlToken[]): number {
  let depth = 0;
  for (let i = 0; i < tokens.length; i += 1) {
    const tok = tokens[i];
    if (tok === undefined) continue;
    if (tok.kind === "punct" && tok.text === "(") depth += 1;
    else if (tok.kind === "punct" && tok.text === ")") depth = Math.max(0, depth - 1);
    else if (depth === 0 && tok.kind === "punct" && tok.text === "=") return i;
  }
  return -1;
}

function readAssignedColumnName(lhs: readonly SqlToken[]): string | null {
  if (lhs.length === 1 && lhs[0]?.kind === "word") return lhs[0].text;
  if (lhs.length === 3 && lhs[0]?.kind === "word" && lhs[1]?.text === "." && lhs[2]?.kind === "word") return lhs[2].text;
  return null;
}

function findCoalesceInRhs(
  rhs: readonly SqlToken[],
  column: string,
  table: string,
  alias: string | null,
  insertMap: ReadonlyMap<string, readonly SqlToken[]> | null,
  out: CoalesceCandidate[],
): void {
  const caseWhenStack: SqlToken[][] = [];
  for (let i = 0; i < rhs.length; i += 1) {
    const tok = rhs[i];
    if (tok === undefined) continue;
    if (tok.text === "(" && isSubqueryStart(rhs, i)) {
      const close = findMatchingParen(rhs, i);
      if (close !== null) { i = close; continue; }
    }
    if (tok.upper === "CASE") { caseWhenStack.push(collectCaseWhenTokens(rhs, i)); continue; }
    if (tok.upper === "END" && caseWhenStack.length > 0) { caseWhenStack.pop(); continue; }
    if ((tok.upper !== "COALESCE" && tok.upper !== "IFNULL") || rhs[i + 1]?.text !== "(") continue;
    const close = findMatchingParen(rhs, i + 1);
    if (close === null) continue;
    inspectCoalesceCall(tok.upper, rhs.slice(i + 2, close), column, table, alias, insertMap, [...caseWhenStack], out);
  }
}

function isSubqueryStart(tokens: readonly SqlToken[], openIndex: number): boolean {
  let idx = openIndex + 1;
  while (tokens[idx]?.text === "(") idx += 1;
  const head = tokens[idx]?.upper;
  return head === "SELECT" || head === "VALUES" || head === "WITH";
}

function collectCaseWhenTokens(tokens: readonly SqlToken[], caseStart: number): SqlToken[] {
  const collected: SqlToken[] = [];
  // Start with `inWhen: true` so Simple `CASE <expr> WHEN <sentinel>` captures its subject expression too.
  const state = { caseDepth: 1, inWhen: true, parenDepth: 0 };
  for (let i = caseStart + 1; i < tokens.length && state.caseDepth > 0; i += 1) {
    const tok = tokens[i];
    if (tok !== undefined && stepCaseWhenState(tok, state)) collected.push(tok);
  }
  return collected;
}

function stepCaseWhenState(
  tok: SqlToken,
  state: { caseDepth: number; inWhen: boolean; parenDepth: number },
): boolean {
  if (tok.text === "(") { state.parenDepth += 1; return state.caseDepth === 1 && state.inWhen; }
  if (tok.text === ")") { state.parenDepth = Math.max(0, state.parenDepth - 1); return state.caseDepth === 1 && state.inWhen; }
  if (state.parenDepth === 0 && tok.kind === "word") {
    if (tok.upper === "CASE") { state.caseDepth += 1; return false; }
    if (tok.upper === "END") { state.caseDepth -= 1; state.inWhen = false; return false; }
    if (state.caseDepth === 1 && tok.upper === "WHEN") { state.inWhen = true; return false; }
    if (state.caseDepth === 1 && (tok.upper === "THEN" || tok.upper === "ELSE")) { state.inWhen = false; return false; }
  }
  return state.caseDepth === 1 && state.inWhen;
}

function inspectCoalesceCall(
  fn: string,
  innerTokens: readonly SqlToken[],
  column: string,
  table: string,
  alias: string | null,
  insertMap: ReadonlyMap<string, readonly SqlToken[]> | null,
  whenGuards: readonly (readonly SqlToken[])[],
  out: CoalesceCandidate[],
): void {
  const args = splitTopLevelCommas(innerTokens);
  const colIndex = args.findIndex((arg) => isStoredColumnRef(arg, column, table, alias));
  if (colIndex <= 0) return;
  for (let i = 0; i < colIndex; i += 1) {
    const arg = args[i];
    if (arg === undefined || arg.length === 0) continue;
    out.push({ column, fn, incoming: extractIncomingRef(arg), insertMap, whenGuards });
  }
}

function isStoredColumnRef(tokens: readonly SqlToken[], column: string, table: string, alias: string | null): boolean {
  const unwrapped = unwrapOuterParens(tokens);
  const target = column.toLowerCase();
  if (unwrapped.length === 1 && unwrapped[0]?.kind === "word") return unwrapped[0].text.toLowerCase() === target;
  if (unwrapped.length === 3 && unwrapped[0]?.kind === "word" && unwrapped[1]?.text === "." && unwrapped[2]?.kind === "word") {
    const qual = unwrapped[0].text.toLowerCase();
    return unwrapped[2].text.toLowerCase() === target && (qual === table || (alias !== null && qual === alias));
  }
  return false;
}

function extractIncomingRef(tokens: readonly SqlToken[]): IncomingRef {
  const unwrapped = unwrapSqlExpr(tokens);
  const only = unwrapped[0];
  if (unwrapped.length === 1 && only !== undefined && isParamToken(only)) return { kind: "param", token: only };
  const isExcluded = unwrapped.length === 3 && unwrapped[0]?.upper === "EXCLUDED" && unwrapped[1]?.text === ".";
  const isMysqlValues = unwrapped.length === 4 && unwrapped[0]?.upper === "VALUES" && unwrapped[1]?.text === "(" && unwrapped[3]?.text === ")";
  const colTok = unwrapped[2];
  if ((isExcluded || isMysqlValues) && colTok?.kind === "word") {
    return { kind: "excluded", column: colTok.text.toLowerCase() };
  }
  return { kind: "sql_expr", tokens: unwrapped };
}

function findBoundArgSets(sqlRoot: Node, source: SourceCode, requiredParams: number): BoundCallSites {
  const argSets: (readonly ESTree.Expression[])[] = [];
  let executed = false;
  for (const use of sqlUsesOf(sqlRoot, source)) {
    if (collectBoundArgsForUse(use, source, requiredParams, argSets)) executed = true;
  }
  return { argSets, executed };
}

function sqlUsesOf(sqlRoot: Node, source: SourceCode): Node[] {
  const outer = outerExpression(sqlRoot);
  const parent = parentOf(outer);
  if (parent?.type !== "VariableDeclarator" || parent.init !== outer || parent.id.type !== "Identifier") return [outer];
  const variable = findVariable(source.getScope(parent.id), parent.id.name);
  if (variable === null || !stableValueBinding(variable)) return [];
  return variable.references
    .filter((ref) => ref.isRead() && !isSqlFragmentUse(ref.identifier))
    .map((ref) => ref.identifier);
}

function isSqlFragmentUse(node: Node): boolean {
  const parent = parentOf(outerExpression(node));
  return parent?.type === "TemplateLiteral" || (parent?.type === "BinaryExpression" && parent.operator === "+");
}

function collectBoundArgsForUse(
  use: Node,
  source: SourceCode,
  requiredParams: number,
  out: (readonly ESTree.Expression[])[],
): boolean {
  const expr = outerExpression(use);
  const parent = parentOf(expr);
  if (parent?.type === "Property" && parent.value === expr) {
    const propArgs = extractConfigObjectArgs(parent, source);
    if (propArgs !== null) out.push(propArgs);
    return propArgs !== null || isSqlConfigProperty(parent);
  }
  if (parent?.type !== "CallExpression") return false;
  const argIdx = parent.arguments.indexOf(expr as ESTree.Argument);
  if (argIdx < 0 || isNonSqlCall(parent)) return false;
  const after = parent.arguments.slice(argIdx + 1);
  if (after.length === 0) {
    collectPreparedStmtArgs(parent, source, requiredParams, out);
    return true;
  }
  const extracted = extractDirectCallArgs(parent, after, source, requiredParams);
  if (extracted !== null) out.push(extracted);
  return true;
}

function isSqlConfigProperty(prop: Extract<Node, { type: "Property" }>): boolean {
  const key = getPropertyName(prop);
  const obj = key === "sql" || key === "text" ? parentOf(prop) : null;
  if (obj?.type !== "ObjectExpression") return false;
  const call = parentOf(outerExpression(obj));
  return call?.type === "CallExpression" && !isNonSqlCall(call);
}

function extractConfigObjectArgs(
  prop: Extract<Node, { type: "Property" }>,
  source: SourceCode,
): readonly ESTree.Expression[] | null {
  const key = getPropertyName(prop);
  const obj = key === "sql" || key === "text" ? parentOf(prop) : null;
  if (obj?.type !== "ObjectExpression") return null;
  for (const item of obj.properties) {
    if (item.type !== "Property") continue;
    const name = getPropertyName(item);
    if (name === "args" || name === "values" || name === "params") return resolveArrayElements(item.value, source);
  }
  return null;
}

function isNonSqlCall(call: ESTree.CallExpression): boolean {
  const callee = unwrapExpression(call.callee);
  if (callee.type === "Identifier") return NON_SQL_CALLEES.has(callee.name);
  if (callee.type !== "MemberExpression") return false;
  const prop = getPropertyName(callee);
  if (prop !== null && NON_SQL_CALLEES.has(prop)) return true;
  const obj = unwrapExpression(callee.object);
  return obj.type === "Identifier" && (obj.name === "console" || obj.name === "assert" || obj.name === "logger");
}

function collectPreparedStmtArgs(
  prepareCall: ESTree.CallExpression,
  source: SourceCode,
  requiredParams: number,
  out: (readonly ESTree.Expression[])[],
): void {
  const direct = extractChainedBindArgs(prepareCall, source, requiredParams);
  if (direct !== null) { out.push(direct); return; }
  const outer = outerExpression(prepareCall);
  const decl = parentOf(outer);
  if (decl?.type !== "VariableDeclarator" || decl.init !== outer || decl.id.type !== "Identifier") return;
  const variable = findVariable(source.getScope(decl.id), decl.id.name);
  if (variable === null || !stableValueBinding(variable)) return;
  for (const ref of variable.references) {
    if (!ref.isRead()) continue;
    const bound = extractChainedBindArgs(ref.identifier, source, requiredParams);
    if (bound !== null) out.push(bound);
  }
}

function extractChainedBindArgs(
  receiver: Node,
  source: SourceCode,
  requiredParams: number,
): readonly ESTree.Expression[] | null {
  const expr = outerExpression(receiver);
  const member = parentOf(expr);
  if (member?.type !== "MemberExpression" || member.object !== expr) return null;
  const method = getPropertyName(member);
  const call = parentOf(outerExpression(member));
  if (call?.type !== "CallExpression" || call.callee !== outerExpression(member)) return null;
  if (method === "bind") return expandArguments(call.arguments, source);
  if (method !== null && BIND_DIRECT_METHODS.has(method) && call.arguments.length > 0) {
    return extractDirectCallArgs(call, call.arguments, source, requiredParams);
  }
  return null;
}

function extractDirectCallArgs(
  call: ESTree.CallExpression,
  rawArgs: readonly ESTree.Argument[],
  source: SourceCode,
  requiredParams: number,
): readonly ESTree.Expression[] | null {
  const { args, strippedTrailing } = stripTrailingCallMeta(rawArgs);
  const first = args[0];
  if (first !== undefined && first.type !== "SpreadElement") {
    const arr = resolveArrayElements(first, source);
    if (arr !== null) return arr;
    if (isArrayParamCall(call)) return null;
    if (args.length === 1) {
      return strippedTrailing || isOpaqueSingleParamArg(first) || requiredParams > 1 ? null : [first];
    }
  }
  const expanded = expandArguments(args, source);
  return expanded !== null && expanded.length >= requiredParams ? expanded : null;
}

function stripTrailingCallMeta(rawArgs: readonly ESTree.Argument[]): {
  readonly args: readonly ESTree.Argument[];
  readonly strippedTrailing: boolean;
} {
  let end = rawArgs.length;
  while (end > 1) {
    const tail = rawArgs[end - 1];
    if (tail === undefined || tail.type === "SpreadElement" || !isTrailingMetaArg(tail)) break;
    end -= 1;
  }
  return { args: rawArgs.slice(0, end), strippedTrailing: end < rawArgs.length };
}

function isTrailingMetaArg(rawNode: Node): boolean {
  const node = unwrapExpression(rawNode);
  return node.type === "ArrowFunctionExpression" || node.type === "FunctionExpression" || node.type === "ObjectExpression";
}

function isArrayParamCall(call: ESTree.CallExpression): boolean {
  const callee = unwrapExpression(call.callee);
  const name = callee.type === "Identifier" ? callee.name
    : callee.type === "MemberExpression" ? getPropertyName(callee)
    : null;
  return name !== null && ARRAY_PARAM_METHODS.has(name);
}

function isOpaqueSingleParamArg(rawNode: Node): boolean {
  const node = unwrapExpression(rawNode);
  if (node.type === "ObjectExpression") return true;
  if (node.type !== "CallExpression") return false;
  const callee = unwrapExpression(node.callee);
  if (callee.type !== "MemberExpression") return false;
  const method = getPropertyName(callee);
  return method !== null && ARRAY_PRODUCING_METHODS.has(method);
}

function expandArguments(args: readonly ESTree.Argument[], source: SourceCode): readonly ESTree.Expression[] | null {
  const out: ESTree.Expression[] = [];
  for (const arg of args) {
    if (arg.type !== "SpreadElement") { out.push(arg); continue; }
    const items = resolveArrayElements(arg.argument, source);
    if (items === null) return null;
    out.push(...items);
  }
  return out;
}

function resolveArrayElements(rawNode: Node, source: SourceCode): readonly ESTree.Expression[] | null {
  const node = unwrapExpression(rawNode);
  if (node.type === "ArrayExpression") return extractArrayLiteralItems(node);
  if (node.type !== "Identifier") return null;
  const init = stableVariableInitializer(node, source);
  if (init === null || !isArrayBindingSafeToInline(init.variable, node)) return null;
  const initNode = unwrapExpression(init.value);
  return initNode.type === "ArrayExpression" ? extractArrayLiteralItems(initNode) : null;
}

function isArrayBindingSafeToInline(variable: TsVariable, useNode: Node): boolean {
  for (const ref of variable.references) {
    if (ref.isWrite()) {
      if (ref.init !== true) return false;
      continue;
    }
    if (ref.identifier === useNode) continue;
    const id = outerExpression(ref.identifier);
    const parent = parentOf(id);
    if (parent?.type !== "MemberExpression" || parent.object !== id || parent.computed || getPropertyName(parent) !== "length") {
      return false;
    }
    const grand = parentOf(outerExpression(parent));
    if (grand?.type === "AssignmentExpression" || grand?.type === "UpdateExpression") return false;
  }
  return true;
}

function extractArrayLiteralItems(array: ESTree.ArrayExpression): readonly ESTree.Expression[] | null {
  const out: ESTree.Expression[] = [];
  for (const el of array.elements) {
    if (el === null || el.type === "SpreadElement") return null;
    out.push(el);
  }
  return out;
}

function checkCandidates(
  candidates: readonly CoalesceCandidate[],
  sites: BoundCallSites,
  sqlRoot: Node,
  source: SourceCode,
  report: (node: Node, column: string, fn: string) => void,
): void {
  if (!sites.executed) return;
  const effectiveSets = sites.argSets.length > 0 ? sites.argSets : [[]];
  for (const candidate of candidates) {
    const offendingNodes = effectiveSets.map((args) => findOffendingNode(candidate, args, sqlRoot, source));
    // If a shared SQL statement binds a nullable value at another call site, the COALESCE keep branch is live.
    if (effectiveSets.length > 1 && offendingNodes.some((node) => node === null)) continue;
    for (const offending of offendingNodes) {
      if (offending !== null) report(offending, candidate.column, candidate.fn);
    }
  }
}

function findOffendingNode(
  candidate: CoalesceCandidate,
  args: readonly ESTree.Expression[],
  sqlRoot: Node,
  source: SourceCode,
): Node | null {
  if (candidate.whenGuards.some((whenTokens) => whenGuardsIncoming(whenTokens, candidate.incoming, args, source))) {
    return null;
  }
  if (candidate.incoming.kind === "param") return checkParamToken(candidate.incoming.token, args, source);
  if (candidate.incoming.kind === "sql_expr") {
    return isSqlValueProvablyNonNull(candidate.incoming.tokens, args, source) ? sqlRoot : null;
  }
  const valTokens = candidate.insertMap?.get(candidate.incoming.column);
  if (valTokens === undefined) return null;
  const unwrapped = unwrapSqlExpr(valTokens);
  const only = unwrapped[0];
  if (unwrapped.length === 1 && only !== undefined && isParamToken(only)) return checkParamToken(only, args, source);
  return isSqlValueProvablyNonNull(unwrapped, args, source) ? sqlRoot : null;
}

function whenGuardsIncoming(
  whenTokens: readonly SqlToken[],
  incoming: IncomingRef,
  args: readonly ESTree.Expression[],
  source: SourceCode,
): boolean {
  if (incoming.kind === "excluded") {
    for (let i = 0; i < whenTokens.length; i += 1) {
      const isExcluded = whenTokens[i]?.upper === "EXCLUDED" && whenTokens[i + 1]?.text === "." &&
        whenTokens[i + 2]?.text.toLowerCase() === incoming.column;
      const isMysqlValues = whenTokens[i]?.upper === "VALUES" && whenTokens[i + 1]?.text === "(" &&
        whenTokens[i + 2]?.text.toLowerCase() === incoming.column && whenTokens[i + 3]?.text === ")";
      if (isExcluded || isMysqlValues) return true;
    }
    return false;
  }
  if (incoming.kind !== "param") return false;
  const targetIdx = incoming.token.paramIndex;
  const targetArg = args[targetIdx];
  const targetText = targetArg === undefined ? null : source.getText(unwrapExpression(targetArg));
  return whenTokens.some((tok) => {
    if (!isParamToken(tok)) return false;
    if (incoming.token.text !== "?" && tok.paramIndex === targetIdx) return true;
    const whenArg = args[tok.paramIndex];
    return targetText !== null && whenArg !== undefined && source.getText(unwrapExpression(whenArg)) === targetText;
  });
}

function checkParamToken(token: SqlToken, args: readonly ESTree.Expression[], source: SourceCode): Node | null {
  if ((token.kind === "param" && token.text === "?" && token.sawDynamicBefore) || token.paramIndex < 0 || token.paramIndex >= args.length) {
    return null;
  }
  const arg = args[token.paramIndex];
  return arg !== undefined && isProvablyNonNull(arg, source, new Set()) ? arg : null;
}

function isSqlValueProvablyNonNull(
  tokens: readonly SqlToken[],
  args: readonly ESTree.Expression[],
  source: SourceCode,
): boolean {
  const unwrapped = unwrapSqlExpr(tokens);
  const first = unwrapped[0];
  if (first === undefined) return false;
  if (unwrapped.length === 1) {
    switch (first.kind) {
      case "string":
      case "number":
        return true;
      case "word":
        return first.upper === "TRUE" || first.upper === "FALSE" || SQL_NON_NULL_ZERO_ARG_FNS.has(first.upper);
      case "param":
      case "template_param":
        return checkParamToken(first, args, source) !== null;
      case "dynamic":
      case "named_param":
      case "punct":
        return false;
    }
  }
  if (first.kind === "word" && unwrapped[1]?.text === "(" && findMatchingParen(unwrapped, 1) === unwrapped.length - 1) {
    const inner = unwrapped.slice(2, -1);
    if (first.upper === "COALESCE" || first.upper === "IFNULL") {
      return splitTopLevelCommas(inner).some((part) => isSqlValueProvablyNonNull(part, args, source));
    }
    if (inner.length === 0 && SQL_NON_NULL_ZERO_ARG_FNS.has(first.upper)) return true;
    return SQL_NON_NULL_DATETIME_FNS.has(first.upper) && inner.length === 1 && inner[0]?.kind === "string" && inner[0].text.toLowerCase() === "now";
  }
  return false;
}

function isProvablyNonNull(rawNode: Node, source: SourceCode, seen: Set<TsVariable>): boolean {
  const node = unwrapExpression(rawNode);
  if (node.type === "ChainExpression") return false;
  if (node.type === "Literal") return isNonNullLiteral(node);
  if (
    node.type === "TemplateLiteral" || node.type === "ArrayExpression" || node.type === "ObjectExpression" ||
    node.type === "NewExpression" || node.type === "FunctionExpression" || node.type === "ArrowFunctionExpression" ||
    node.type === "ClassExpression" || node.type === "BinaryExpression" || node.type === "UpdateExpression"
  ) {
    return true;
  }
  if (node.type === "UnaryExpression") return node.operator !== "void";
  if (node.type === "LogicalExpression") return isLogicalNonNull(node, source, seen);
  if (node.type === "ConditionalExpression") return isProvablyNonNull(node.consequent, source, seen) && isProvablyNonNull(node.alternate, source, seen);
  if (node.type === "SequenceExpression") {
    const last = node.expressions[node.expressions.length - 1];
    return last !== undefined && isProvablyNonNull(last, source, seen);
  }
  if (node.type === "AssignmentExpression") return isAssignmentNonNull(node, source, seen);
  if (node.type === "CallExpression") return isCallNonNull(node, source, seen);
  return node.type === "Identifier" && isIdentifierNonNull(node, source, seen);
}

function isNonNullLiteral(node: Extract<Node, { type: "Literal" }>): boolean {
  if (node.value !== null) return true;
  const extended = node as { readonly regex?: unknown; readonly bigint?: unknown };
  return extended.regex !== undefined || extended.bigint !== undefined;
}

function isLogicalNonNull(node: ESTree.LogicalExpression, source: SourceCode, seen: Set<TsVariable>): boolean {
  switch (node.operator) {
    case "??":
      return isProvablyNonNull(node.left, source, seen) || isProvablyNonNull(node.right, source, seen);
    case "||":
      return isProvablyNonNull(node.right, source, seen) || isProvablyTruthy(node.left);
    case "&&":
      return isProvablyNonNull(node.left, source, seen) && isProvablyNonNull(node.right, source, seen);
  }
}

function isProvablyTruthy(rawNode: Node): boolean {
  const node = unwrapExpression(rawNode);
  if (
    node.type === "ArrayExpression" || node.type === "ObjectExpression" || node.type === "NewExpression" ||
    node.type === "FunctionExpression" || node.type === "ArrowFunctionExpression" || node.type === "ClassExpression"
  ) {
    return true;
  }
  if (node.type === "TemplateLiteral") return node.quasis.some((q) => (q.value.cooked ?? q.value.raw).length > 0);
  if (node.type !== "Literal") return false;
  const extended = node as { readonly regex?: unknown; readonly bigint?: string };
  if (extended.regex !== undefined) return true;
  if (extended.bigint !== undefined) return extended.bigint !== "0";
  return Boolean(node.value);
}

function isAssignmentNonNull(node: ESTree.AssignmentExpression, source: SourceCode, seen: Set<TsVariable>): boolean {
  if (node.operator === "=" || node.operator === "??=" || node.operator === "||=") {
    return isProvablyNonNull(node.right, source, seen);
  }
  return node.operator !== "&&=";
}

function isIdentifierNonNull(node: Identifier, source: SourceCode, seen: Set<TsVariable>): boolean {
  if (node.name === "undefined") return false;
  const variable = findVariable(source.getScope(node), node.name);
  if (variable === null || seen.has(variable) || variable.defs.length !== 1) return false;
  const def = variable.defs[0];
  if (def?.type !== "Variable") return false;
  const declarator = def.node as ESTree.VariableDeclarator;
  if (!isLexicalVariableDeclarator(declarator) || declarator.id.type !== "Identifier" || declarator.init === null) return false;
  const owner = enclosingFunction(declarator);
  if (owner !== null && declarator.range[1] >= node.range[0]) return false;
  seen.add(variable);
  try {
    if (!isProvablyNonNull(declarator.init, source, seen)) return false;
    if (stableValueBinding(variable)) return true;
    return owner !== null && owner === enclosingFunction(node) && allLocalWritesNonNull(variable, owner, source, seen);
  } finally {
    seen.delete(variable);
  }
}

function allLocalWritesNonNull(
  variable: TsVariable,
  owner: Node,
  source: SourceCode,
  seen: Set<TsVariable>,
): boolean {
  for (const ref of variable.references) {
    if (!ref.isWrite() || ref.init === true) continue;
    if (enclosingFunction(ref.identifier) !== owner) return false;
    const id = outerExpression(ref.identifier);
    const parent = parentOf(id);
    if (parent?.type === "UpdateExpression") continue;
    if (parent?.type !== "AssignmentExpression" || parent.left !== id || !isAssignmentNonNull(parent, source, seen)) {
      return false;
    }
  }
  return true;
}

function isCallNonNull(
  node: ESTree.CallExpression,
  source: SourceCode,
  seen: Set<TsVariable>,
  options: { readonly requireBuiltinReturn?: boolean } = {},
): boolean {
  const callee = unwrapExpression(node.callee);
  if (callee.type === "Identifier") return NON_NULL_GLOBALS.has(callee.name) && isUnshadowedGlobal(callee, source);
  if (callee.type !== "MemberExpression" || callee.optional) return false;
  const method = getPropertyName(callee);
  if (method === null) return false;
  const obj = unwrapExpression(callee.object);
  if (obj.type === "Identifier" && isUnshadowedGlobal(obj, source)) {
    if (obj.name === "Math") return true;
    if (NON_NULL_STATIC_METHODS[obj.name]?.has(method) === true) {
      return !(options.requireBuiltinReturn === true && obj.name === "Object" && OBJECT_RETURN_STATIC_METHODS.has(method));
    }
    if (obj.name === "JSON" && method === "stringify") return isJsonStringifyNonNull(node, source, seen);
  }
  if (UNAMBIGUOUS_INSTANCE_METHODS.has(method)) return !hasExplicitNonBuiltinType(callee.object, source);
  return RECEIVER_CHECKED_METHODS.has(method) && isKnownBuiltinReceiver(callee.object, source, seen);
}

function isJsonStringifyNonNull(node: ESTree.CallExpression, source: SourceCode, seen: Set<TsVariable>): boolean {
  const firstArg = node.arguments[0];
  if (firstArg === undefined || firstArg.type === "SpreadElement") return false;
  // A custom replacer (2nd arg) can return `undefined` at top level, making JSON.stringify return `undefined`.
  if (node.arguments.length >= 2) {
    const second = node.arguments[1];
    if (second === undefined || second.type === "SpreadElement" || !isNullOrUndefinedNode(second)) return false;
  }
  return isProvablyJsonStringifiable(firstArg, source, seen);
}

function isNullOrUndefinedNode(rawNode: Node): boolean {
  const node = unwrapExpression(rawNode);
  return (node.type === "Literal" && node.value === null) || (node.type === "Identifier" && node.name === "undefined");
}

function isKnownBuiltinReceiver(rawNode: Node, source: SourceCode, seen: Set<TsVariable>): boolean {
  const node = unwrapExpression(rawNode);
  if (
    node.type === "Literal" || node.type === "TemplateLiteral" || node.type === "ArrayExpression" ||
    node.type === "BinaryExpression"
  ) {
    return node.type !== "Literal" || isNonNullLiteral(node);
  }
  if (node.type === "NewExpression") {
    const callee = unwrapExpression(node.callee);
    return callee.type === "Identifier" && (callee.name === "Date" || callee.name === "String" || callee.name === "Array");
  }
  if (node.type === "CallExpression") return isCallNonNull(node, source, seen, { requireBuiltinReturn: true });
  if (node.type === "LogicalExpression") {
    switch (node.operator) {
      case "??":
      case "||":
        return isKnownBuiltinReceiver(node.right, source, seen) && isCompatibleLogicalReceiverLhs(node.left, node.right, source, seen);
      case "&&":
        return isKnownBuiltinReceiver(node.left, source, seen) && isKnownBuiltinReceiver(node.right, source, seen);
    }
  }
  if (node.type === "ConditionalExpression") {
    return isKnownBuiltinReceiver(node.consequent, source, seen) && isKnownBuiltinReceiver(node.alternate, source, seen);
  }
  return node.type === "Identifier" && isIdentifierBuiltinReceiver(node, source, seen);
}

function isCompatibleLogicalReceiverLhs(
  rawLeft: Node,
  rawRight: Node,
  source: SourceCode,
  seen: Set<TsVariable>,
): boolean {
  if (isKnownBuiltinReceiver(rawLeft, source, seen) || hasNullableBuiltinTsType(rawLeft, source)) return true;
  // Allow `(unannotated.messages ?? [])` for array defaults unless LHS is explicitly typed as a non-builtin interface/class.
  return unwrapExpression(rawRight).type === "ArrayExpression" && !hasExplicitNonBuiltinType(rawLeft, source);
}

function hasExplicitNonBuiltinType(rawNode: Node, source: SourceCode): boolean {
  const typeNode = declaredTsTypeOf(rawNode, source);
  return typeNode !== null && !isNullableBuiltinTsTypeNode(typeNode);
}

function hasNullableBuiltinTsType(rawNode: Node, source: SourceCode): boolean {
  const typeNode = declaredTsTypeOf(rawNode, source);
  return typeNode !== null && isNullableBuiltinTsTypeNode(typeNode);
}

function declaredTsTypeOf(rawNode: Node, source: SourceCode): Node | null {
  if (rawNode.type === "TSAsExpression" || rawNode.type === "TSTypeAssertion" || rawNode.type === "TSSatisfiesExpression") {
    return rawNode.typeAnnotation;
  }
  const node = unwrapExpression(rawNode);
  if (node.type !== "Identifier") return null;
  const variable = findVariable(source.getScope(node), node.name);
  const def = variable?.defs.length === 1 ? variable.defs[0] : undefined;
  if (def === undefined) return null;
  const typed = def.name as { readonly typeAnnotation?: { readonly typeAnnotation?: Node } | null };
  return typed.typeAnnotation?.typeAnnotation ?? null;
}

function isNullableBuiltinTsTypeNode(node: Node): boolean {
  if (isBuiltinTsType(node)) return true;
  if (node.type === "TSUnionType" && node.types.length > 0) {
    return node.types.every((member) => member.type === "TSNullKeyword" || member.type === "TSUndefinedKeyword" || isBuiltinTsType(member));
  }
  return false;
}

function isIdentifierBuiltinReceiver(node: Identifier, source: SourceCode, seen: Set<TsVariable>): boolean {
  const variable = findVariable(source.getScope(node), node.name);
  if (variable === null || seen.has(variable) || variable.defs.length !== 1) return false;
  const def = variable.defs[0];
  if (def === undefined) return false;
  if (hasBuiltinTypeAnnotation(def.name)) return true;
  if (def.type !== "Variable") return false;
  const declarator = def.node as ESTree.VariableDeclarator;
  if (
    !isLexicalVariableDeclarator(declarator) ||
    declarator.id.type !== "Identifier" || declarator.init === null || !stableValueBinding(variable) ||
    (enclosingFunction(declarator) !== null && declarator.range[1] >= node.range[0])
  ) {
    return false;
  }
  seen.add(variable);
  try {
    return isKnownBuiltinReceiver(declarator.init, source, seen);
  } finally {
    seen.delete(variable);
  }
}

function hasBuiltinTypeAnnotation(node: Node): boolean {
  const typed = node as { readonly optional?: boolean; readonly typeAnnotation?: { readonly typeAnnotation?: Node } | null };
  if (typed.optional === true || typed.typeAnnotation?.typeAnnotation == null) return false;
  return isBuiltinTsType(typed.typeAnnotation.typeAnnotation);
}

function isBuiltinTsType(node: Node): boolean {
  if (
    node.type === "TSStringKeyword" || node.type === "TSNumberKeyword" || node.type === "TSBooleanKeyword" ||
    node.type === "TSBigIntKeyword" || node.type === "TSArrayType" || node.type === "TSLiteralType"
  ) {
    return true;
  }
  if (node.type === "TSTypeOperator") return node.operator === "readonly" && isBuiltinTsType(node.typeAnnotation);
  if (node.type === "TSTypeReference") return node.typeName.type === "Identifier" && BUILTIN_TYPE_NAMES.has(node.typeName.name);
  return node.type === "TSUnionType" && node.types.length > 0 && node.types.every(isBuiltinTsType);
}

function isProvablyJsonStringifiable(rawNode: Node, source: SourceCode, seen: Set<TsVariable>): boolean {
  const node = unwrapExpression(rawNode);
  if (node.type === "ChainExpression") return false;
  if (node.type === "Literal") return (node as { readonly bigint?: unknown }).bigint === undefined;
  if (node.type === "ObjectExpression") return !hasToJsonProperty(node);
  if (node.type === "NewExpression") return isJsonSafeNewExpression(node);
  if (
    node.type === "TemplateLiteral" || node.type === "ArrayExpression" ||
    node.type === "BinaryExpression" || node.type === "UpdateExpression"
  ) {
    return true;
  }
  if (node.type === "UnaryExpression") return node.operator !== "void";
  if (node.type === "LogicalExpression") return isLogicalJsonStringifiable(node, source, seen);
  if (node.type === "ConditionalExpression") {
    return isProvablyJsonStringifiable(node.consequent, source, seen) && isProvablyJsonStringifiable(node.alternate, source, seen);
  }
  if (node.type === "CallExpression") return isCallJsonStringifiable(node, source, seen);
  return node.type === "Identifier" && isIdentifierJsonStringifiable(node, source, seen);
}

function isLogicalJsonStringifiable(node: ESTree.LogicalExpression, source: SourceCode, seen: Set<TsVariable>): boolean {
  switch (node.operator) {
    case "??":
      return isProvablyJsonStringifiable(node.left, source, seen) || isProvablyJsonStringifiable(node.right, source, seen);
    case "||":
      return isProvablyJsonStringifiable(node.right, source, seen) || isProvablyTruthy(node.left);
    case "&&":
      return isProvablyJsonStringifiable(node.left, source, seen) && isProvablyJsonStringifiable(node.right, source, seen);
  }
}

function hasToJsonProperty(node: ESTree.ObjectExpression): boolean {
  return node.properties.some((prop) => prop.type === "Property" && getPropertyName(prop) === "toJSON");
}

function isJsonSafeNewExpression(node: ESTree.NewExpression): boolean {
  const callee = unwrapExpression(node.callee);
  return callee.type === "Identifier" && JSON_SAFE_CONSTRUCTORS.has(callee.name);
}

function isCallJsonStringifiable(node: ESTree.CallExpression, source: SourceCode, seen: Set<TsVariable>): boolean {
  if (isCallNonNull(node, source, seen)) return true;
  const callee = unwrapExpression(node.callee);
  if (callee.type !== "MemberExpression" || callee.optional) return false;
  const method = getPropertyName(callee);
  return method !== null && JSON_ARRAY_METHODS.has(method) && isKnownBuiltinReceiver(callee.object, source, seen);
}

function isIdentifierJsonStringifiable(node: Identifier, source: SourceCode, seen: Set<TsVariable>): boolean {
  if (node.name === "undefined") return false;
  const resolved = stableVariableInitializer(node, source);
  if (resolved === null || seen.has(resolved.variable)) return false;
  seen.add(resolved.variable);
  try {
    return isProvablyJsonStringifiable(resolved.value, source, seen);
  } finally {
    seen.delete(resolved.variable);
  }
}

function isUnshadowedGlobal(identifier: Identifier, source: SourceCode): boolean {
  const variable = findVariable(source.getScope(identifier), identifier.name);
  return variable === null || variable.defs.length === 0;
}

function stableVariableInitializer(
  identifier: Identifier,
  source: SourceCode,
): { readonly variable: TsVariable; readonly value: ESTree.Expression } | null {
  const variable = findVariable(source.getScope(identifier), identifier.name);
  if (variable === null || variable.defs.length !== 1 || !stableValueBinding(variable)) return null;
  const def = variable.defs[0];
  if (def?.type !== "Variable") return null;
  const declarator = def.node as ESTree.VariableDeclarator;
  if (
    !isLexicalVariableDeclarator(declarator) ||
    declarator.id.type !== "Identifier" || declarator.init === null ||
    (enclosingFunction(declarator) !== null && declarator.range[1] >= identifier.range[0])
  ) {
    return null;
  }
  return { variable, value: declarator.init };
}

function isLexicalVariableDeclarator(declarator: ESTree.VariableDeclarator): boolean {
  const declaration = parentOf(declarator);
  return declaration?.type === "VariableDeclaration" && (declaration.kind === "const" || declaration.kind === "let");
}

function unwrapSqlExpr(tokens: readonly SqlToken[]): readonly SqlToken[] {
  let slice = unwrapOuterParens(tokens);
  while (slice.length > 0) {
    if (slice[0]?.upper === "CAST" && slice[1]?.text === "(" && findMatchingParen(slice, 1) === slice.length - 1) {
      const inner = slice.slice(2, -1);
      const asIndex = findTopLevelWord(inner, "AS");
      if (asIndex <= 0) break;
      slice = unwrapOuterParens(inner.slice(0, asIndex));
      continue;
    }
    const castIndex = findTrailingTypeCast(slice);
    if (castIndex <= 0) break;
    slice = unwrapOuterParens(slice.slice(0, castIndex));
  }
  return slice;
}

function unwrapOuterParens(tokens: readonly SqlToken[]): readonly SqlToken[] {
  let slice = tokens;
  while (slice.length >= 2 && slice[0]?.text === "(" && findMatchingParen(slice, 0) === slice.length - 1) {
    slice = slice.slice(1, -1);
  }
  return slice;
}

function findTopLevelWord(tokens: readonly SqlToken[], upper: string): number {
  let depth = 0;
  for (let i = 0; i < tokens.length; i += 1) {
    const tok = tokens[i];
    if (tok === undefined) continue;
    if (tok.text === "(") depth += 1;
    else if (tok.text === ")") depth = Math.max(0, depth - 1);
    else if (depth === 0 && tok.kind === "word" && tok.upper === upper) return i;
  }
  return -1;
}

function findTrailingTypeCast(tokens: readonly SqlToken[]): number {
  let depth = 0;
  let lastCast = -1;
  for (let i = 0; i < tokens.length; i += 1) {
    const tok = tokens[i];
    if (tok === undefined) continue;
    if (tok.text === "(") depth += 1;
    else if (tok.text === ")") depth = Math.max(0, depth - 1);
    else if (depth === 0 && tok.kind === "punct" && tok.text === "::") lastCast = i;
  }
  return lastCast > 0 && isValidSqlTypeSpec(tokens.slice(lastCast + 1)) ? lastCast : -1;
}

function isValidSqlTypeSpec(tokens: readonly SqlToken[]): boolean {
  if (tokens.length === 0 || tokens[0]?.kind !== "word") return false;
  let i = 0;
  while (i < tokens.length) {
    const next = nextSqlTypeTokenIndex(tokens, i);
    if (next === null) return false;
    i = next;
  }
  return true;
}

function nextSqlTypeTokenIndex(tokens: readonly SqlToken[], i: number): number | null {
  const tok = tokens[i];
  if (tok === undefined) return null;
  if (tok.kind === "word") return i + 1;
  if (tok.text === "." && tokens[i + 1]?.kind === "word") return i + 2;
  if (tok.text === "(") {
    const close = findMatchingParen(tokens, i);
    return close !== null && isTypeModifierList(tokens.slice(i + 1, close)) ? close + 1 : null;
  }
  if (tok.text === "[" && tokens[i + 1]?.text === "]") return i + 2;
  if (tok.text === "[" && tokens[i + 1]?.kind === "number" && tokens[i + 2]?.text === "]") return i + 3;
  return null;
}

function isTypeModifierList(tokens: readonly SqlToken[]): boolean {
  return tokens.length > 0 && tokens.every((tok) => tok.kind === "number" || tok.kind === "word" || tok.text === ",");
}

function findMatchingParen(tokens: readonly SqlToken[], openIndex: number): number | null {
  let depth = 0;
  for (let i = openIndex; i < tokens.length; i += 1) {
    const tok = tokens[i];
    if (tok === undefined) continue;
    if (tok.text === "(") depth += 1;
    else if (tok.text === ")") {
      depth -= 1;
      if (depth === 0) return i;
    }
  }
  return null;
}

function splitTopLevelCommas(tokens: readonly SqlToken[]): SqlToken[][] {
  const parts: SqlToken[][] = [];
  let current: SqlToken[] = [];
  let depth = 0;
  let caseDepth = 0;
  for (const tok of tokens) {
    if (tok.text === "(") depth += 1;
    else if (tok.text === ")") depth = Math.max(0, depth - 1);
    else if (depth === 0 && tok.upper === "CASE") caseDepth += 1;
    else if (depth === 0 && tok.upper === "END") caseDepth = Math.max(0, caseDepth - 1);
    if (depth === 0 && caseDepth === 0 && tok.kind === "punct" && tok.text === ",") {
      parts.push(current);
      current = [];
      continue;
    }
    current.push(tok);
  }
  if (current.length > 0 || parts.length > 0) parts.push(current);
  return parts;
}

function isParamToken(token: SqlToken): boolean {
  return token.kind === "param" || token.kind === "template_param";
}
