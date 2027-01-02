/** @fileoverview _stored-row — whether a row read from SQL that fails its `safeParse` looks like a row that isn't there. */

import type { ESTree, Identifier, Node, SourceCode, TsVariable } from "../types.js";
import { forEachOwnAstChild, isErasedExpression, isFunction, outerExpression, parentOf, unwrapExpression } from "../utils/ast.js";
import { isPresent } from "../utils/is-present.js";
import { createLogMatcher } from "../utils/logging.js";
import { initializerOf, queryText, receiverOf } from "../utils/sql-query.js";
import { calleeName, variableOf } from "../utils/sql-transaction.js";
import { sqlTextOf, stripSqlNoise } from "../utils/sql.js";
import { behindConstants, enclosingFunction, isConstDeclaration, typeOnlyReference } from "../utils/stable-value-binding.js";
import { getPropertyName, shortCircuits, staticValue } from "../utils/static-string.js";
import { compared, DIRECTIVE, documentsFailure, isAggregate, isNoRows, isSame, isUnknown, nameOf, OTHER_SOURCE, readOf, selectIn, stripSubqueries } from "./_no-row-return.js";
import { zodFactory, zodObjectShape, zodSchemaChain } from "./_zod-schema.js";

const READ = /^\s*SELECT\b[^;]*\bFROM\b[^;]*;?\s*$/u;
const WRITE = /^\s*(?:DELETE\s+FROM|INSERT\s+(?:OR\s+\w+\s+)?INTO|REPLACE\s+INTO|UPDATE)\s+(?!\S*cache)[^;]*\bRETURNING\b[^;]*;?\s*$/u;
const JSON_EXTRACT_HEAD = /^\s*SELECT\s+json_extract\s*\(/iu;
const JSON_EXTRACT_TAIL = /^\s*(?:AS\s+(?:\w+\s+)?)?FROM\b/iu;
const CACHE = /cache/iu;
const FROM = /\bFROM\b/iu;
const ROW_LIST = /^(?:results|rows)$/u;
const NAMES_BROKEN_ROW = /\b(?:best.effort|broken|corrupt\w*|drop(?:s|ped)?|errors?|fail(?:s|ed|ing|ures?)?|ignor\w+|invalid|malformed|skip\w*|throws?|unreadable)\b/iu;
const COLLECTS = /^(?:add|push|set)$/u;
const OBSERVES = /^(?:audit|capture\w*|error|info|log|metric|record\w*|report\w*|track\w*|warn)$/iu;
const ERROR_CALL = /\b(?:err|left)\b|bad|broken|corrupt|denied|deny|error|fail|invalid|notfound|refus|reject/iu;
const FALLBACK_WRITE = /^(?:claim|create|default|fallback|insert|loadFresh|open|rebuild|save|seed|upsert|write)/iu;
const HTTP_RESPONSE_METHOD = /^(?:body|html|json|send|text)$/u;
const ERROR_PROP = /^(?:error|errors)$/u;
const COUNT_OP = /^(?:[!=]==?|[<>]=?|-)$/u;
const COLLECTION_COUNT = /^(?:length|size)$/u;
const SQL_WRAPPER = /sql/iu;
const MAX_HELPER_DEPTH = 2;
const BARE_COLUMNS: ReadonlySet<string> = new Set(["boolean", "int", "number", "string"]);
const ABSENCE: ReadonlySet<string> = new Set(["nullable", "nullish", "optional"]);
const ENDS: ReadonlySet<Node["type"]> = new Set(["ArrowFunctionExpression", "Property", "ReturnStatement", "SpreadElement"]);
const LOGS = createLogMatcher();
const OTHER = Symbol("something that is not empty or not known");
const DROPPED = Symbol("the loop goes on with the next row");
const LEAVES = Symbol("no expression above");
const FALLS_ON = Symbol("the statements below decide");

type Range = readonly [number, number];
type FunctionNode = ESTree.Function | ESTree.ArrowFunctionExpression;
type RowListUse = ESTree.CallExpression | ESTree.ForOfStatement;

/** A value at a node, up to where it ends, such as a `return`. `read` is where its variable is read. */
interface Answer {
  readonly node: Node;
  readonly value: unknown;
  readonly read: Node;
  readonly branch?: ESTree.IfStatement;
}

interface SingleRow {
  readonly reads: readonly Node[];
  readonly listExpr: Node | null;
  readonly missing: null | undefined;
}

interface ParamBinding {
  readonly fn: FunctionNode;
  readonly index: number;
  readonly variable: TsVariable;
}

interface HelperContext {
  readonly fn: FunctionNode;
  readonly paramIdx: number;
  readonly schemaIdx: number;
  readonly hasDataRead: boolean;
  readonly failVal: unknown;
  readonly fnMatchesAbsence: (missing: null | undefined) => boolean;
  readonly visited: Set<FunctionNode>;
  readonly depth: number;
}

const ROW_LIST_CACHE = new WeakMap<ESTree.Program, WeakMap<Node, boolean>>();

/** The value that `X.safeParse(value)` or `z.safeParse(X, value)` checks. */
export function safeParseInput(node: Node, source: Readonly<SourceCode>): Node | null {
  if (node.type !== "CallExpression" || node.optional) return null;
  const callee = unwrapExpression(node.callee);
  const standalone = zodFactory(callee, source) === "safeParse";
  if (!standalone && (callee.type !== "MemberExpression" || callee.optional || getPropertyName(callee) !== "safeParse")) return null;
  const input = node.arguments[standalone ? 1 : 0];
  return input === undefined || input.type === "SpreadElement" ? null : unwrapExpression(input);
}

interface Flaw {
  readonly messageId: "droppedRows" | "hiddenRow";
  readonly data: Record<string, string>;
}

export function storedRowFlaw(call: ESTree.CallExpression, source: SourceCode): Flaw | null {
  const input = safeParseInput(call, source);
  if (input === null || isCache(call, source) || cannotFailSchema(schemaOf(call, source), source)) return null;
  const listInfo = resolveRowList(input, call, source);
  if (listInfo !== null) return listFlaw(call, listInfo.list, listInfo.direct, source);
  const row = oneRow(input, source);
  if (row === null) return helperRowFlaw(call, input, source);
  return singleRowFlaw(call, row, source);
}

function resolveRowList(input: Node, call: ESTree.CallExpression, source: SourceCode): { readonly list: RowListUse; readonly direct: boolean } | null {
  const list = enclosingRowList(input, source);
  if (list === null) return null;
  if (isRowList(rowsOf(list), source)) return { list, direct: true };
  return isHelperRowList(rowsOf(list), call, source) ? { list, direct: false } : null;
}

function listFlaw(call: ESTree.CallExpression, list: RowListUse, direct: boolean, source: SourceCode): Flaw | null {
  const reads = resultReads(call, source);
  if (reads === null) return null;
  const skipped: Range[] = [];
  const answers = [...follow(reads.success, false, skipped, source, list), ...follow(reads.data, undefined, skipped, source, list)];
  if (answers.length === 0 || hasReason(list, answers, source)) return null;
  return answers.every((answer) => dropsRow(answer, list)) && (!direct || !countsRows(rowsOf(list), list.range, source))
    ? { messageId: "droppedRows", data: {} } : null;
}

function singleRowFlaw(call: ESTree.CallExpression, row: SingleRow, source: SourceCode): Flaw | null {
  const reads = resultReads(call, source);
  if (reads === null || reads.data.length === 0) return null;
  const skipped: Range[] = [];
  const answers = [...follow(reads.success, false, skipped, source, null), ...follow(reads.data, undefined, skipped, source, null)];
  if (answers.length === 0 || hasReason(call, answers, source) ||
    !answers.every((answer) => isSilentRowAnswer(answer, source)) || !matchesAbsenceAt(row, answers, source)) return null;
  return { messageId: "hiddenRow", data: { absent: row.missing === null ? "nullable" : "optional", missing: String(row.missing) } };
}

function isSilentRowAnswer(answer: Answer, source: SourceCode): boolean {
  if (!answer.value || isNoRows(answer.value)) return true;
  return answer.value === FALLS_ON && answer.branch !== undefined && isSilentFallThrough(answer.branch, source);
}

function isSilentFallThrough(ifStmt: ESTree.IfStatement, source: SourceCode): boolean {
  if (ifStmt.alternate !== null || !consequentReturns(ifStmt.consequent)) return false;
  const block = parentOf(ifStmt);
  if (block?.type !== "BlockStatement" || !isFunction(parentOf(block) ?? block)) return false;
  const tail = block.body.slice(block.body.indexOf(ifStmt) + 1);
  return tail.length > 0 && isFallbackTail(tail, source);
}

function consequentReturns(node: ESTree.Statement): boolean {
  if (node.type === "ReturnStatement") return node.argument !== null;
  if (node.type !== "BlockStatement") return false;
  const last = node.body.at(-1);
  return last?.type === "ReturnStatement" && last.argument !== null;
}

function isFallbackTail(tail: readonly ESTree.Statement[], source: SourceCode): boolean {
  let hasFallback = false;
  const stack: Node[] = [...tail];
  for (let current = stack.pop(); current !== undefined; current = stack.pop()) {
    if (isFallThroughDisqualifier(current, source)) return false;
    if (!hasFallback && isFallbackAction(current, source)) hasFallback = true;
    if (isFunction(current)) continue;
    forEachOwnAstChild(current, (child) => {
      stack.push(child);
      return false;
    });
  }
  return hasFallback;
}

function isFallThroughDisqualifier(node: Node, source: SourceCode): boolean {
  if (node.type === "ThrowStatement") return true;
  if (node.type === "ReturnStatement") return isDistinctErrorReturn(node.argument, source);
  if (node.type !== "CallExpression") return false;
  const name = callTargetName(node);
  return LOGS.isLoggingCall(node) || (name !== null && (OBSERVES.test(name) || ERROR_CALL.test(name))) || isErrorHttpCall(node, source);
}

function isFallbackAction(node: Node, source: SourceCode): boolean {
  if (node.type === "TaggedTemplateExpression") return rowQuery(node, source) !== null;
  if (node.type === "ReturnStatement" && node.argument !== null) {
    const val = valueOf(node.argument);
    return !val || isNoRows(val);
  }
  if (node.type !== "CallExpression") return false;
  const name = callTargetName(node);
  if (name !== null && FALLBACK_WRITE.test(name)) return true;
  return node.arguments.some((arg) => arg.type !== "SpreadElement" && rowQuery(arg, source) !== null);
}

function callTargetName(call: ESTree.CallExpression): string | null {
  const direct = calleeName(call);
  if (direct !== null) return direct;
  const callee = unwrapExpression(call.callee);
  return callee.type === "MemberExpression" && callee.property.type === "PrivateIdentifier" ? callee.property.name : null;
}

function isDistinctErrorReturn(argument: ESTree.Expression | null, source: SourceCode): boolean {
  if (argument === null) return false;
  const expr = behindConstants(argument, source);
  if (expr.type === "ObjectExpression" || expr.type === "NewExpression") return true;
  if (expr.type !== "CallExpression") return false;
  const name = callTargetName(expr);
  return (name !== null && ERROR_CALL.test(name)) || isErrorHttpCall(expr, source);
}

function isErrorHttpCall(call: ESTree.CallExpression, source: SourceCode): boolean {
  const name = calleeName(call);
  if (name === "status") {
    const [arg] = call.arguments;
    return arg !== undefined && arg.type !== "SpreadElement" && hasErrorStatus(arg, source);
  }
  if (name === null || !HTTP_RESPONSE_METHOD.test(name)) return false;
  const [bodyArg, initArg] = call.arguments;
  if (initArg !== undefined && initArg.type !== "SpreadElement" && hasErrorStatus(initArg, source)) return true;
  if (bodyArg === undefined || bodyArg.type === "SpreadElement") return false;
  const body = behindConstants(bodyArg, source);
  if (body.type !== "ObjectExpression") return false;
  return body.properties.some((prop) => {
    if (prop.type !== "Property") return false;
    const propName = getPropertyName(prop);
    return (propName !== null && ERROR_PROP.test(propName)) || (propName === "ok" && staticValue(prop.value)?.value === false);
  });
}

function hasErrorStatus(initArg: ESTree.Expression, source: SourceCode): boolean {
  const init = behindConstants(initArg, source);
  const direct = staticValue(init)?.value;
  if (typeof direct === "number") return direct >= 400;
  if (init.type !== "ObjectExpression") return false;
  return init.properties.some((prop) => {
    if (prop.type !== "Property" || getPropertyName(prop) !== "status") return false;
    const code = staticValue(behindConstants(prop.value, source))?.value;
    return typeof code === "number" && code >= 400;
  });
}

function matchesAbsenceAt(row: SingleRow, answers: readonly Answer[], source: SourceCode): boolean {
  const absentAnswers = follow(row.reads, row.missing, [], source, null);
  const matched = absentAnswers.every(({ value }) => value === FALLS_ON || answers.some((answer) => isSame(answer.value, value)));
  return matched && !hasDistinctEmptyListGuard(row.listExpr, answers, source);
}

function hasDistinctEmptyListGuard(listExpr: Node | null, answers: readonly Answer[], source: SourceCode): boolean {
  if (listExpr === null) return false;
  const lengths = lengthReadsOf(listExpr, source);
  if (lengths.length === 0) return false;
  return !follow(lengths, 0, [], source, null).every(({ value }) => value === FALLS_ON || answers.some((answer) => isSame(answer.value, value)));
}

function oneRow(input: Node, source: SourceCode): SingleRow | null {
  // The `await ….first()`, `results.at(0)`, or `const [row] = …` behind the input.
  const row = behindConstants(input, source);
  if (row.type === "AwaitExpression") {
    const read = behindConstants(row.argument, source);
    if (read.type !== "CallExpression" || calleeName(read) !== "first" || read.arguments.length > 0) return null;
    const sql = readOf(read, source, (node) => rowQuery(node, source));
    if (sql === null || givesOneResult(sql) || isSingleJsonExtract(sql)) return null;
    return { reads: [row], listExpr: null, missing: hasUndefinedCheck(row, source) ? undefined : null };
  }
  if (isFirstOf(row)) {
    const listExpr = row.type === "MemberExpression" ? row.object : receiverOf(row);
    return listExpr !== null && isRowList(listExpr, source) ? { reads: [row], listExpr, missing: undefined } : null;
  }
  if (row.type !== "Identifier") return null;
  const variable = variableOf(row, source);
  const def = variable?.defs[0];
  if (def?.type !== "Variable" || def.node.type !== "VariableDeclarator" || def.node.init === null ||
    !isConstDeclaration(def.parent) || def.node.id.type !== "ArrayPattern" || def.node.id.elements[0] !== def.name ||
    !isRowList(def.node.init, source)) return null;
  return { reads: variableReads(variable) ?? [row], listExpr: def.node.init, missing: undefined };
}

function isSingleJsonExtract(sql: string): boolean {
  const head = JSON_EXTRACT_HEAD.exec(sql);
  if (head === null) return false;
  let depth = 1;
  let pos = head[0].length;
  while (pos < sql.length && depth > 0) {
    if (sql[pos] === "(") depth++;
    else if (sql[pos] === ")") depth--;
    pos++;
  }
  return depth === 0 && JSON_EXTRACT_TAIL.test(sql.slice(pos));
}

function hasUndefinedCheck(row: Node, source: SourceCode): boolean {
  return (constantReads(row, source) ?? []).some((id) => {
    const parent = parentOf(outerExpression(id));
    if (parent?.type !== "BinaryExpression") return false;
    const other = unwrapExpression(parent.left === outerExpression(id) ? parent.right : parent.left);
    return other.type === "Identifier" && other.name === "undefined";
  });
}

function isFirstOf(node: Node): boolean {
  const index = node.type === "MemberExpression" && node.computed ? node.property : node.type === "CallExpression" && calleeName(node) === "at" ? node.arguments[0] : null;
  return staticValue(index)?.value === 0;
}

function givesOneResult(sql: string): boolean {
  // `SELECT COUNT(*) …` and `SELECT EXISTS (…)`, which has no FROM of its own.
  return isAggregate(sql) || /^\s*SELECT\b/u.test(sql) && !FROM.test(stripSubqueries(sql));
}

function schemaOf(call: ESTree.CallExpression, source: SourceCode): Node | undefined {
  const callee = unwrapExpression(call.callee);
  return zodFactory(callee, source) === "safeParse" ? call.arguments[0] : callee.type === "MemberExpression" ? callee.object : undefined;
}

function cannotFailSchema(schema: Node | undefined, source: SourceCode): boolean {
  // `z.object({ seq: z.number() })`: a typed column doesn't break that.
  const isBare = (node: Node | undefined, factories: ReadonlySet<string>): ESTree.CallExpression | null => {
    const chain = node === undefined ? null : zodSchemaChain(initializerOf(node, source), source);
    return chain !== null && factories.has(chain.factory) && chain.methods.every(({ name }) => ABSENCE.has(name)) ? chain.base : null;
  };
  const object = isBare(schema, new Set(["object"]));
  const [column, ...others] = object === null ? [] : zodObjectShape(object, source)?.properties ?? [];
  return column?.type === "Property" && others.length === 0 && isBare(column.value, BARE_COLUMNS) !== null;
}

function rowQuery(node: Node, source: SourceCode): string | null {
  const direct = selectIn(node, source) ?? writeIn(node, source);
  if (direct !== null) return direct;
  const expanded = expandedQuery(node, source);
  if (expanded !== null) return expanded;
  const unwrapped = behindConstants(node, source);
  if (unwrapped.type !== "CallExpression" || !SQL_WRAPPER.test(calleeName(unwrapped) ?? "")) return null;
  const [first] = unwrapped.arguments;
  if (first === undefined || first.type === "SpreadElement") return null;
  return selectIn(first, source) ?? writeIn(first, source) ?? expandedQuery(first, source);
}

function expandedQuery(node: Node, source: SourceCode): string | null {
  const text = expandedQueryText(node, source, new Set());
  const sql = stripSqlNoise(text);
  return (READ.test(sql) || WRITE.test(sql)) && !OTHER_SOURCE.test(text) ? sql : null;
}

function expandedQueryText(node: Node, source: SourceCode, seen: Set<Node>): string {
  const value = initializerOf(node, source);
  if (seen.has(value)) return "?";
  seen.add(value);
  if (value.type === "BinaryExpression" && value.operator === "+") {
    return expandedQueryText(value.left, source, seen) + expandedQueryText(value.right, source, seen);
  }
  if (value.type === "TemplateLiteral") {
    const parts: string[] = [];
    for (let i = 0; i < value.quasis.length; i++) {
      const quasi = value.quasis[i];
      if (quasi !== undefined) parts.push(quasi.value.cooked ?? quasi.value.raw);
      const expr = value.expressions[i];
      if (expr !== undefined) parts.push(expandedQueryText(expr, source, seen));
    }
    return parts.join("");
  }
  return sqlTextOf(value) ?? "?";
}

function writeIn(node: Node, source: SourceCode): string | null {
  const text = queryText(node, source);
  const sql = stripSqlNoise(text);
  return WRITE.test(sql) && !OTHER_SOURCE.test(text) ? sql : null;
}

function enclosingRowList(input: Node, source: SourceCode): RowListUse | null {
  // The `rows.flatMap((row) => …)` or `for (const row of rows)` that gives the input.
  const name = variableOf(behindConstants(input, source), source)?.defs[0]?.name;
  const holder = name === undefined ? null : parentOf(name);
  const isCallback = holder !== null && isFunction(holder) && holder.params[0] === name;
  const declaration = holder?.type === "VariableDeclarator" && holder.id === name ? parentOf(holder) : null;
  const use = isCallback ? parentOf(holder) : declaration === null ? null : parentOf(declaration);
  return use?.type === "CallExpression" && isCallback ? use : use?.type === "ForOfStatement" && use.left === declaration ? use : null;
}

function rowsOf(use: RowListUse): Node {
  return use.type === "ForOfStatement" ? use.right : receiverOf(use) ?? use;
}

function isRowList(rows: Node, source: SourceCode): boolean {
  let cache = ROW_LIST_CACHE.get(source.ast);
  if (cache === undefined) {
    cache = new WeakMap();
    ROW_LIST_CACHE.set(source.ast, cache);
  }
  const cached = cache.get(rows);
  if (cached !== undefined) return cached;
  const seen = new Set<Node>();
  let node: Node | null = rowListInit(rows, source);
  while (node !== null && !seen.has(node)) {
    seen.add(node);
    if (node.type === "AwaitExpression") node = rowListInit(node.argument, source);
    else if (node.type === "MemberExpression" && ROW_LIST.test(getPropertyName(node) ?? "")) node = rowListInit(node.object, source);
    else if (node.type === "Identifier") node = rowListInit(node, source);
  }
  const sql = node === null || (node.type === "CallExpression" && calleeName(node) === "first")
    ? null : readOf(node, source, (arg) => rowQuery(arg, source));
  const result = sql !== null && !givesOneResult(sql);
  cache.set(rows, result);
  return result;
}

function rowListInit(node: Node, source: SourceCode): Node | null {
  const unwrapped = unwrapExpression(node);
  if (unwrapped.type !== "Identifier") return unwrapped;
  const def = variableOf(unwrapped, source)?.defs[0];
  if (def?.type !== "Variable" || def.node.type !== "VariableDeclarator" || def.node.init === null || def.parent?.type !== "VariableDeclaration" || def.parent.kind !== "const") return unwrapped;
  switch (def.node.id.type) {
    case "Identifier":
      return unwrapExpression(def.node.init);
    case "ObjectPattern": {
      const matched = def.node.id.properties.find((prop) => prop.type === "Property" && prop.value === def.name);
      return matched !== undefined && ROW_LIST.test(getPropertyName(matched) ?? "") ? unwrapExpression(def.node.init) : null;
    }
    case "ArrayPattern":
      return promiseAllElement(def.node.init, def.node.id.elements.indexOf(def.name));
    case "AssignmentPattern":
      return null;
  }
}

function promiseAllElement(init: ESTree.Expression, index: number): Node | null {
  if (index < 0) return null;
  const awaited = unwrapExpression(init);
  const call = awaited.type === "AwaitExpression" ? unwrapExpression(awaited.argument) : null;
  if (call?.type !== "CallExpression" || calleeName(call) !== "all") return null;
  const receiver = receiverOf(call);
  if (receiver?.type !== "Identifier" || receiver.name !== "Promise") return null;
  const list = call.arguments[0];
  if (list?.type !== "ArrayExpression" || list.elements.slice(0, index + 1).some((el) => el === null || el.type === "SpreadElement")) return null;
  const element = list.elements[index];
  return element != null && element.type !== "SpreadElement" ? unwrapExpression(element) : null;
}

function dropsRow({ node, value }: Answer, list: RowListUse): boolean {
  if (list.type === "ForOfStatement") return value === DROPPED && (node === list.body || parentOf(node) === list.body);
  const [callback] = list.arguments;
  if (node !== callback && (node.type !== "ReturnStatement" || enclosingFunction(node) !== callback)) return false;
  const method = calleeName(list);
  if (method === "map") return value == null && isPresenceFilteredMap(list);
  return method === "flatMap" ? isNoRows(value) : method === "filter" && !value;
}

function isPresenceFilteredMap(mapCall: ESTree.CallExpression): boolean {
  const next = parentOf(mapCall);
  if (next?.type !== "MemberExpression" || getPropertyName(next) !== "filter") return false;
  const filterCall = parentOf(next);
  return filterCall?.type === "CallExpression" && filterCall.callee === next && isPurePresenceFilter(filterCall.arguments[0]);
}

function isPurePresenceFilter(arg: ESTree.Expression | ESTree.SpreadElement | undefined): boolean {
  if (arg === undefined || arg.type === "SpreadElement") return false;
  const pred = unwrapExpression(arg);
  if (pred.type === "Identifier") return pred.name === "Boolean";
  const single = singleReturnExpr(pred);
  return single !== null && isNullishRejection(single.body, single.param);
}

function singleReturnExpr(pred: Node): { readonly body: Node; readonly param: string } | null {
  if (!isFunction(pred)) return null;
  const [first, extra] = pred.params;
  if (first?.type !== "Identifier" || extra !== undefined || pred.body === null) return null;
  if (pred.body.type !== "BlockStatement") return { body: unwrapExpression(pred.body), param: first.name };
  const [stmt, second] = pred.body.body;
  return stmt?.type === "ReturnStatement" && second === undefined && stmt.argument !== null
    ? { body: unwrapExpression(stmt.argument), param: first.name } : null;
}

function isNullishRejection(body: Node, param: string): boolean {
  if (body.type === "Identifier") return body.name === param;
  if (body.type === "CallExpression" && body.callee.type === "Identifier" && body.callee.name === "Boolean") {
    const [only, extra] = body.arguments;
    return only?.type === "Identifier" && only.name === param && extra === undefined;
  }
  if (body.type === "UnaryExpression" && body.operator === "!" && body.argument.type === "UnaryExpression" && body.argument.operator === "!") {
    return body.argument.argument.type === "Identifier" && body.argument.argument.name === param;
  }
  if (body.type !== "BinaryExpression" || (body.operator !== "!==" && body.operator !== "!=")) return false;
  const [left, right] = [unwrapExpression(body.left), unwrapExpression(body.right)];
  const isParam = (n: Node): boolean => n.type === "Identifier" && n.name === param;
  const isNullish = (n: Node): boolean => (n.type === "Literal" && n.value === null) || (n.type === "Identifier" && n.name === "undefined");
  return (isParam(left) && isNullish(right)) || (isParam(right) && isNullish(left));
}

function lengthReadsOf(expr: Node, source: SourceCode): Node[] {
  const target = unwrapExpression(expr);
  if (target.type === "Identifier") return memberReads(variableOf(target, source), "length");
  if (target.type !== "MemberExpression") return [];
  const prop = getPropertyName(target);
  if (prop === null) return [];
  return memberReads(variableOf(target.object, source), prop)
    .map((mid) => parentProperty(mid, "length"))
    .filter(isPresent);
}

function memberReads(variable: TsVariable | null, prop: string): Node[] {
  return (variable?.references ?? [])
    .map(({ identifier }) => parentProperty(identifier, prop))
    .filter(isPresent);
}

function parentProperty(node: Node, prop: string): Node | null {
  const parent = parentOf(node);
  return parent?.type === "MemberExpression" && parent.object === node && getPropertyName(parent) === prop ? parent : null;
}

function countsRows(rowsExpr: Node, listRange: Range, source: SourceCode): boolean {
  // `results.length - tickets.length`, `out.size < total`, or `okCount < results.length` compares dropped rows against the source list.
  const direct = lengthReadsOf(rowsExpr, source);
  const lengths: Node[] = [...direct, ...direct.flatMap((node) => constantReads(node, source) ?? [])];
  return lengths.some((length) => {
    const parent = parentOf(length);
    if (parent?.type !== "BinaryExpression" || !COUNT_OP.test(parent.operator) || parent.range[1] < listRange[1]) return false;
    const other = parent.left === length ? parent.right : parent.left;
    const resolved = behindConstants(other, source);
    return (resolved.type === "MemberExpression" && COLLECTION_COUNT.test(getPropertyName(resolved) ?? "")) ||
      isLoopCounter(resolved, listRange, source);
  });
}

function isLoopCounter(node: Node, listRange: Range, source: SourceCode): boolean {
  const id = unwrapExpression(node);
  if (id.type !== "Identifier") return false;
  const variable = variableOf(id, source);
  const def = variable?.defs[0];
  if (variable === null || def?.type !== "Variable" || def.node.type !== "VariableDeclarator") return false;
  return variable.references.some((ref) => {
    if (ref.init === true) return false;
    const refRange = ref.identifier.range;
    if (refRange[0] < listRange[0] || refRange[1] > listRange[1]) return false;
    const holder = outerExpression(ref.identifier);
    const parent = parentOf(holder);
    return ref.isWrite() || (parent?.type === "UpdateExpression" && parent.argument === holder);
  });
}

function isCache(call: Node, source: SourceCode): boolean {
  // A cache may always miss.
  if (call.type === "CallExpression" && CACHE.test(source.getText(call.callee))) return true;
  for (let owner = parentOf(call); owner !== null; owner = parentOf(owner)) {
    if (isFunction(owner) && CACHE.test(nameOf(owner, source))) return true;
    if (owner.type === "ClassDeclaration" || owner.type === "ClassExpression") {
      if (CACHE.test(owner.id?.name ?? "")) return true;
      const impls = owner.implements ?? [];
      if (impls.length > 0 && impls.every((impl) => CACHE.test(source.getText(impl.expression)))) return true;
    }
  }
  return false;
}

function resultReads(call: ESTree.CallExpression, source: SourceCode): { readonly data: Node[]; readonly success: Node[] } | null {
  // Each `.success` and `.data` of the result, or null when other code sees the result or its error.
  const reads: { data: Node[]; success: Node[] } = { data: [], success: [] };
  for (const result of constantReads(call, source) ?? [call]) {
    const holder = outerExpression(result);
    const member = parentOf(holder);
    if (member?.type === "VariableDeclarator" && member.init === holder && member.id.type === "ObjectPattern") {
      if (!isConstDeclaration(parentOf(member)) || !collectPatternReads(member.id, reads, source)) return null;
      continue;
    }
    const name = member?.type === "MemberExpression" && member.object === holder ? getPropertyName(member) : null;
    if (member === null || name !== "data" && name !== "success") return null;
    reads[name].push(member);
  }
  return reads;
}

function collectPatternReads(
  pattern: ESTree.ObjectPattern,
  reads: { data: Node[]; success: Node[] },
  source: SourceCode,
): boolean {
  for (const property of pattern.properties) {
    if (property.type !== "Property" || property.value.type !== "Identifier") return false;
    const name = getPropertyName(property);
    if (name !== "data" && name !== "success") return false;
    const refs = variableReads(variableOf(property.value, source));
    if (refs === null) return false;
    reads[name].push(...refs);
  }
  return true;
}

function variableReads(variable: TsVariable | null): Identifier[] | null {
  return variable?.references.filter((reference) => !reference.isWrite() && !typeOnlyReference(reference)).map(({ identifier }) => identifier) ?? null;
}

function constantReads(value: Node, source: SourceCode): Identifier[] | null {
  // The uses of the constant that holds the value.
  const holder = outerExpression(value);
  const declarator = parentOf(holder);
  if (declarator?.type !== "VariableDeclarator" || declarator.init !== holder || !isConstDeclaration(parentOf(declarator))) return null;
  return variableReads(variableOf(declarator.id, source));
}

function paramOf(node: Node, source: SourceCode): ParamBinding | null {
  const id = behindConstants(node, source);
  if (id.type !== "Identifier") return null;
  const variable = variableOf(id, source);
  const def = variable?.defs[0];
  if (variable === null || def?.type !== "Parameter" || !isFunction(def.node)) return null;
  const index = def.node.params.indexOf(def.name);
  return index >= 0 ? { fn: def.node, index, variable } : null;
}

function helperRefs(fn: FunctionNode, source: SourceCode): Identifier[] {
  let found: ReturnType<SourceCode["getDeclaredVariables"]>[number] | undefined;
  if (fn.type === "FunctionDeclaration" && fn.id !== null) {
    const fnId = fn.id;
    found = source.getDeclaredVariables(fn).find((candidate) => candidate.identifiers.includes(fnId));
  } else {
    const holder = parentOf(outerExpression(fn));
    if (holder?.type === "VariableDeclarator" && holder.id.type === "Identifier" && isConstDeclaration(parentOf(holder))) {
      found = source.getDeclaredVariables(holder)[0];
    }
  }
  return found === undefined ? [] : found.references.filter((reference) => !reference.isWrite()).map(({ identifier }) => identifier);
}

function schemaParamIndex(call: ESTree.CallExpression, fn: FunctionNode, source: SourceCode): number {
  const schema = schemaOf(call, source);
  const bound = schema === undefined ? null : paramOf(schema, source);
  return bound?.fn === fn ? bound.index : -1;
}

function directCallArg(parent: ESTree.CallExpression, use: Node, paramIdx: number, schemaIdx: number, source: SourceCode): ESTree.Expression | null {
  if (parent.callee !== use || isCache(parent, source)) return null;
  const arg = parent.arguments[paramIdx];
  if (arg === undefined || arg.type === "SpreadElement" || (schemaIdx >= 0 && cannotFailSchema(parent.arguments[schemaIdx], source))) return null;
  return arg;
}

function isHelperRowList(
  rowsExpr: Node,
  call: ESTree.CallExpression,
  source: SourceCode,
  visited: Set<FunctionNode> = new Set(),
  depth = 0,
): boolean {
  if (depth >= MAX_HELPER_DEPTH) return false;
  const param = paramOf(rowsExpr, source);
  if (param === null || visited.has(param.fn)) return false;
  visited.add(param.fn);
  const schemaIdx = depth === 0 ? schemaParamIndex(call, param.fn, source) : -1;
  for (const ref of helperRefs(param.fn, source)) {
    const use = outerExpression(ref);
    const parent = parentOf(use);
    if (parent?.type !== "CallExpression" || hasReason(parent, [], source)) continue;
    const arg = directCallArg(parent, use, param.index, schemaIdx, source);
    if (arg === null) continue;
    if (isRowList(arg, source) ? !countsRows(arg, parent.range, source) : isHelperRowList(arg, call, source, visited, depth + 1)) return true;
  }
  return false;
}

function exitsFunction(node: Node, fn: FunctionNode): boolean {
  return node === fn || (node.type === "ReturnStatement" && enclosingFunction(node) === fn);
}

function uniformFailureExit(answers: readonly Answer[], fn: FunctionNode): { readonly found: true; readonly value: unknown } | null {
  const [first] = answers;
  if (first === undefined || (Boolean(first.value) && !isNoRows(first.value)) ||
    !answers.every(({ node, value }) => isSame(value, first.value) && exitsFunction(node, fn))) return null;
  return { found: true, value: first.value };
}

function helperRowFlaw(call: ESTree.CallExpression, input: Node, source: SourceCode): Flaw | null {
  const param = paramOf(input, source);
  if (param === null) return null;
  const reads = resultReads(call, source);
  if (reads === null) return null;
  const skipped: Range[] = [];
  const answers = [...follow(reads.success, false, skipped, source, null), ...follow(reads.data, undefined, skipped, source, null)];
  if (answers.length === 0 || hasReason(call, answers, source)) return null;
  const failure = uniformFailureExit(answers, param.fn);
  if (failure === null) return null;
  const paramReads = variableReads(param.variable) ?? [];
  const fnAbsentCache = new Map<null | undefined, boolean>();
  const fnMatchesAbsence = (missing: null | undefined): boolean => {
    const cached = fnAbsentCache.get(missing);
    if (cached !== undefined) return cached;
    const ok = follow(paramReads, missing, [], source, null).every(({ value }) => value === FALLS_ON || isSame(failure.value, value));
    fnAbsentCache.set(missing, ok);
    return ok;
  };
  return scanHelperCallers({
    fn: param.fn,
    paramIdx: param.index,
    schemaIdx: schemaParamIndex(call, param.fn, source),
    hasDataRead: reads.data.length > 0,
    failVal: failure.value,
    fnMatchesAbsence,
    visited: new Set([param.fn]),
    depth: 0,
  }, source);
}

function scanHelperCallers(ctx: HelperContext, source: SourceCode): Flaw | null {
  for (const ref of helperRefs(ctx.fn, source)) {
    const use = outerExpression(ref);
    const parent = parentOf(use);
    if (parent?.type !== "CallExpression") continue;
    const flaw = namedCallbackFlaw(parent, use, ctx, source) ?? directCallFlaw(parent, use, ctx, source);
    if (flaw !== null) return flaw;
  }
  return null;
}

function namedCallbackFlaw(parent: ESTree.CallExpression, use: Node, ctx: HelperContext, source: SourceCode): Flaw | null {
  if (parent.arguments[0] !== use || ctx.paramIdx !== 0 || ctx.schemaIdx >= 0) return null;
  const listExpr = receiverOf(parent);
  if (listExpr === null || !isRowList(listExpr, source) || isCache(parent, source) ||
    countsRows(listExpr, parent.range, source) || hasReason(parent, [], source)) return null;
  const method = calleeName(parent);
  const drops = (method === "flatMap" && isNoRows(ctx.failVal)) || (method === "filter" && !ctx.failVal) ||
    (method === "map" && ctx.failVal == null && isPresenceFilteredMap(parent));
  return drops ? { messageId: "droppedRows", data: {} } : null;
}

function directCallFlaw(parent: ESTree.CallExpression, use: Node, ctx: HelperContext, source: SourceCode): Flaw | null {
  const arg = directCallArg(parent, use, ctx.paramIdx, ctx.schemaIdx, source);
  if (arg === null) return null;
  const listUse = enclosingRowList(arg, source);
  if (listUse !== null && isRowList(rowsOf(listUse), source)) {
    const callerAnswers = follow([parent], ctx.failVal, [], source, listUse);
    if (callerAnswers.length > 0 && callerAnswers.every((answer) => dropsRow(answer, listUse)) &&
      !countsRows(rowsOf(listUse), listUse.range, source) && !hasReason(listUse, callerAnswers, source)) {
      return { messageId: "droppedRows", data: {} };
    }
    return null;
  }
  const single = ctx.hasDataRead ? oneRow(arg, source) : null;
  if (single !== null) return helperSingleRowFlaw(parent, single, ctx, source);
  return nestedHelperFlaw(parent, arg, ctx, source);
}

function helperSingleRowFlaw(parent: ESTree.CallExpression, single: SingleRow, ctx: HelperContext, source: SourceCode): Flaw | null {
  if (!ctx.fnMatchesAbsence(single.missing)) return null;
  const callerAnswers = follow([parent], ctx.failVal, [], source, null);
  if (callerAnswers.length === 0 || hasReason(parent, callerAnswers, source) ||
    !callerAnswers.every((answer) => isSilentRowAnswer(answer, source)) || !matchesAbsenceAt(single, callerAnswers, source)) return null;
  return { messageId: "hiddenRow", data: { absent: single.missing === null ? "nullable" : "optional", missing: String(single.missing) } };
}

function nestedHelperFlaw(parent: ESTree.CallExpression, arg: ESTree.Expression, ctx: HelperContext, source: SourceCode): Flaw | null {
  if (ctx.depth + 1 >= MAX_HELPER_DEPTH) return null;
  const outerParam = paramOf(arg, source);
  if (outerParam === null || ctx.visited.has(outerParam.fn)) return null;
  const callerAnswers = follow([parent], ctx.failVal, [], source, null);
  if (callerAnswers.length === 0 || hasReason(parent, callerAnswers, source)) return null;
  const outerFailure = uniformFailureExit(callerAnswers, outerParam.fn);
  if (outerFailure === null) return null;
  ctx.visited.add(outerParam.fn);
  const outerReads = variableReads(outerParam.variable) ?? [];
  const outerAbsentCache = new Map<null | undefined, boolean>();
  const outerMatchesAbsence = (missing: null | undefined): boolean => {
    const cached = outerAbsentCache.get(missing);
    if (cached !== undefined) return cached;
    const absent = follow(outerReads, missing, [], source, null);
    const reachesInner = absent.length === 0 || absent.some(({ value }) => value === FALLS_ON);
    const ok = absent.every(({ value }) => value === FALLS_ON || isSame(outerFailure.value, value)) &&
      (!reachesInner || ctx.fnMatchesAbsence(missing));
    outerAbsentCache.set(missing, ok);
    return ok;
  };
  const passedSchema = ctx.schemaIdx >= 0 ? parent.arguments[ctx.schemaIdx] : undefined;
  const outerSchema = passedSchema !== undefined && passedSchema.type !== "SpreadElement" ? paramOf(passedSchema, source) : null;
  const nextSchemaIdx = outerSchema?.fn === outerParam.fn ? outerSchema.index : -1;
  return scanHelperCallers({
    ...ctx,
    fn: outerParam.fn,
    paramIdx: outerParam.index,
    schemaIdx: nextSchemaIdx,
    failVal: outerFailure.value,
    fnMatchesAbsence: outerMatchesAbsence,
    depth: ctx.depth + 1,
  }, source);
}

function follow(reads: readonly Node[], start: unknown, skipped: Range[], source: SourceCode, list: RowListUse | null): Answer[] {
  // Each read gives `start`. Uses that say nothing about it are left out, and so is code in `skipped`, which doesn't run then.
  const answers: Answer[] = [];
  const pending: Answer[] = reads.map((read) => ({ node: read, read, value: start }));
  const seen = new Set<Node>(reads);
  const enqueue = (node: Node, read: Node, value: unknown): void => {
    if (seen.has(node)) return;
    seen.add(node);
    pending.push({ node, read, value });
  };
  const isSkipped = ({ range }: Node): boolean => skipped.some(([from, to]) => from <= range[0] && range[1] <= to);
  for (const answer of pending) {
    const { node, read, value } = answer;
    const parent = parentOf(node);
    if (parent === null) continue;
    const constants = constantReads(node, source);
    if (constants !== null) {
      for (const constant of constants) enqueue(constant, constant, value);
      continue;
    }
    skipped.push(...unreached(parent, answer));
    if (parent.type === "IfStatement") {
      const exit = exitOf(parent, value);
      answers.push(exit.value === FALLS_ON ? { read, ...exit, branch: parent } : { read, ...exit });
    } else if (ENDS.has(parent.type)) answers.push({ read, node: parent, value: answersCaller(parent, list) ? value : OTHER });
    else stepAbove(parent, answer, start, enqueue, answers);
  }
  return answers.filter(({ read }) => !isSkipped(read));
}

function stepAbove(
  parent: Node,
  answer: Answer,
  start: unknown,
  enqueue: (node: Node, read: Node, value: unknown) => void,
  answers: Answer[],
): void {
  const next = valueAbove(parent, answer);
  if (next !== LEAVES) enqueue(parent, answer.read, next);
  else if (!isLink(parent, answer.node) && (answer.value !== start || answer.value === false)) {
    answers.push({ read: answer.read, node: parent, value: OTHER });
  }
}

function answersCaller(endNode: Node, list: RowListUse | null): boolean {
  if (endNode.type === "ReturnStatement") return true;
  if (endNode.type === "ArrowFunctionExpression") {
    return list !== null ? list.type === "CallExpression" && list.arguments[0] === endNode : !insideThrowOrCall(endNode);
  }
  if (endNode.type === "SpreadElement" && parentOf(endNode)?.type === "ArrayExpression") return !insideThrowOrObserverCall(endNode);
  // Property or object SpreadElement: only counts as answering the caller when it flows into a return or list callback, not a log/report/throw.
  let current: Node = endNode;
  for (let parent = parentOf(current); parent !== null; current = parent, parent = parentOf(current)) {
    if (parent.type === "ReturnStatement") return true;
    if (parent.type === "ArrowFunctionExpression" && parent.body === current) return answersCaller(parent, list);
    if (parent.type === "ObjectExpression" || parent.type === "Property" || parent.type === "SpreadElement" || parent.type === "ArrayExpression" || isErasedExpression(parent) ||
      (parent.type === "CallExpression" && calleeName(parent) === "json")) continue;
    return false;
  }
  return false;
}

function insideThrowOrCall(node: Node): boolean {
  for (let parent = parentOf(node); parent !== null; parent = parentOf(parent)) {
    if (parent.type === "ThrowStatement" || parent.type === "CallExpression" || parent.type === "NewExpression") return true;
    if (isFunction(parent)) return false;
  }
  return false;
}

function insideThrowOrObserverCall(node: Node): boolean {
  for (let parent = parentOf(node); parent !== null; parent = parentOf(parent)) {
    if (parent.type === "ThrowStatement" || parent.type === "NewExpression" ||
      (parent.type === "CallExpression" && (LOGS.isLoggingCall(parent) || OBSERVES.test(calleeName(parent) ?? "")))) {
      return true;
    }
    if (isFunction(parent)) return false;
  }
  return false;
}

function unreached(parent: Node, { node, value }: Answer): Range[] {
  if (isUnknown(value)) return [];
  if (parent.type === "LogicalExpression") return parent.left === node && shortCircuits(parent.operator, value) ? [parent.right.range] : [];
  if (parent.type !== "ConditionalExpression" && parent.type !== "IfStatement" || parent.test !== node) return [];
  const other = value ? parent.alternate : parent.consequent;
  const ranges: Range[] = other === null ? [] : [other.range];
  if (parent.type === "IfStatement" && !isOpen(exitOf(parent, value).value)) ranges.push([parent.range[1], parentOf(parent)?.range[1] ?? 0]);
  return ranges;
}

function isOpen(value: unknown): boolean {
  return value === OTHER || value === FALLS_ON;
}

function isLink(parent: Node, node: Node): boolean {
  return parent.type === "MemberExpression" && parent.object === node || parent.type === "CallExpression" && parent.callee === node;
}

function valueAbove(parent: Node, { node, read, value }: Answer): unknown {
  // `row?.a.b` is undefined as a whole, but `row.a` throws or doesn't run.
  if (parent.type === "MemberExpression" || parent.type === "CallExpression") return isLink(parent, node) && value == null && (parent.optional || node !== read) ? undefined : LEAVES;
  if (isErasedExpression(parent) || parent.type === "ChainExpression") return value;
  if (parent.type === "UnaryExpression") return parent.operator === "!" && !isUnknown(value) ? !value : OTHER;
  if (parent.type === "BinaryExpression") return parent.left === node ? compared(parent.operator, value, valueOf(parent.right)) : compared(parent.operator, valueOf(parent.left), value);
  return parent.type === "LogicalExpression" || parent.type === "ConditionalExpression" ? chosenValue(parent, node, value) : LEAVES;
}

function chosenValue(parent: ESTree.ConditionalExpression | ESTree.LogicalExpression, node: Node, value: unknown): unknown {
  if (parent.type === "ConditionalExpression") return parent.test !== node || isUnknown(value) ? value : valueOf(value ? parent.consequent : parent.alternate);
  if (parent.left !== node) return typeof value === "boolean" && value !== (parent.operator === "||") ? OTHER : value;
  return isUnknown(value) || shortCircuits(parent.operator, value) ? value : valueOf(parent.right);
}

function valueOf(input: Node): unknown {
  const node = unwrapExpression(input);
  if (node.type === "Identifier" && node.name === "undefined") return undefined;
  if (node.type === "SequenceExpression" || (node.type === "UnaryExpression" && node.operator === "void" && node.argument.type !== "Literal")) return OTHER;
  const known = staticValue(node);
  return known === null ? OTHER : known.value;
}

function exitOf(node: ESTree.IfStatement, test: unknown): Pick<Answer, "node" | "value"> {
  // What the function returns after the test. A branch that does anything else first may leave a trace.
  if (isUnknown(test)) return { node, value: OTHER };
  const block = parentOf(node);
  const branch = test ? node.consequent : node.alternate;
  const next = branch ?? (block?.type === "BlockStatement" ? block.body[block.body.findIndex((statement) => statement === node) + 1] : undefined);
  const last = node.consequent.type === "BlockStatement" ? node.consequent.body.at(-1) : node.consequent;
  const collects = last?.type === "ExpressionStatement" && last.expression.type === "CallExpression" && COLLECTS.test(calleeName(last.expression) ?? "");
  const exit = next?.type === "BlockStatement" ? next.body[0] : next;
  if (exit?.type === "ContinueStatement" || next === undefined && collects) return { node, value: DROPPED };
  const value = exit?.type !== "ReturnStatement" ? OTHER : exit.argument === null ? undefined : valueOf(exit.argument);
  return { node: exit ?? node, value: branch === null && isUnknown(value) ? FALLS_ON : value };
}

function hasReason(call: Node, answers: readonly Answer[], source: SourceCode): boolean {
  // A comment from above the statement down to the answer, or one above the function that names broken rows.
  let first: Node = call;
  for (let parent = parentOf(first); parent !== null && !/^(?:BlockStatement|Program|SwitchCase)$/u.test(parent.type) && !isFunction(parent); parent = parentOf(first)) first = parent;
  const lastLine = Math.max(call.loc.end.line, ...answers.map(({ node }) => node.loc.end.line));
  const inside = source.getAllComments().filter(({ loc, range }) => range[0] >= first.range[0] && loc.start.line <= lastLine);
  if ([...source.getCommentsBefore(first), ...inside].some(({ value }) => !DIRECTIVE.test(value))) return true;
  for (let fn = enclosingFunction(call); fn !== null; fn = enclosingFunction(fn)) if (documentsFailure(fn, source, NAMES_BROKEN_ROW)) return true;
  return false;
}
