/** @fileoverview _stored-row — whether a row read from SQL that fails its `safeParse` looks like a row that isn't there. */

import type { ESTree, Identifier, Node, SourceCode, TsVariable } from "../types.js";
import { isErasedExpression, isFunction, outerExpression, parentOf, unwrapExpression } from "../utils/ast.js";
import { isPresent } from "../utils/is-present.js";
import { createLogMatcher } from "../utils/logging.js";
import { initializerOf, queryText, receiverOf } from "../utils/sql-query.js";
import { calleeName, variableOf } from "../utils/sql-transaction.js";
import { stripSqlNoise } from "../utils/sql.js";
import { behindConstants, enclosingFunction, isConstDeclaration, typeOnlyReference } from "../utils/stable-value-binding.js";
import { getPropertyName, shortCircuits, staticValue } from "../utils/static-string.js";
import { compared, DIRECTIVE, documentsFailure, isAggregate, isNoRows, isSame, isUnknown, nameOf, OTHER_SOURCE, readOf, selectIn } from "./_no-row-return.js";
import { zodFactory, zodObjectShape, zodSchemaChain } from "./_zod-schema.js";

const WRITE = /^\s*(?:DELETE\s+FROM|INSERT\s+(?:OR\s+\w+\s+)?INTO|REPLACE\s+INTO|UPDATE)\s+(?!\S*cache)[^;]*\bRETURNING\b[^;]*;?\s*$/u;
const CACHE = /cache/iu;
const FROM = /\bFROM\b/iu;
const ROW_LIST = /^(?:results|rows)$/u;
const NAMES_BROKEN_ROW = /\b(?:best.effort|broken|corrupt\w*|drop(?:s|ped)?|errors?|fail(?:s|ed|ing|ures?)?|ignor\w+|invalid|malformed|skip\w*|throws?|unreadable)\b/iu;
const COLLECTS = /^(?:add|push|set)$/u;
const OBSERVES = /^(?:audit|capture\w*|error|info|log|metric|record\w*|report\w*|track\w*|warn)$/iu;
const BARE_COLUMNS: ReadonlySet<string> = new Set(["boolean", "number", "string"]);
const ABSENCE: ReadonlySet<string> = new Set(["nullable", "nullish", "optional"]);
const ENDS: ReadonlySet<Node["type"]> = new Set(["ArrowFunctionExpression", "Property", "ReturnStatement", "SpreadElement"]);
const LOGS = createLogMatcher();
const OTHER = Symbol("something that is not empty or not known");
const DROPPED = Symbol("the loop goes on with the next row");
const LEAVES = Symbol("no expression above");
const FALLS_ON = Symbol("the statements below decide");

type Range = readonly [number, number];

/** A value at a node, up to where it ends, such as a `return`. `read` is where its variable is read. */
interface Answer {
  readonly node: Node;
  readonly value: unknown;
  readonly read: Node;
}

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
  if (input === null) return null;
  const list = rowListUse(input, source);
  const row = list === null ? oneRow(input, source) : null;
  if (list === null && row === null || isCache(call, source) || cannotFail(call, source)) return null;
  const reads = resultReads(call, source);
  if (reads === null) return null;
  const skipped: Range[] = [];
  const answers = [...follow(reads.success, false, skipped, source, list), ...follow(reads.data, undefined, skipped, source, list)];
  if (answers.length === 0 || hasReason(list ?? call, answers, source)) return null;
  if (list !== null) return answers.every((answer) => dropsRow(answer, list)) && !countsRows(list, source) ? { messageId: "droppedRows", data: {} } : null;
  // `safeParse(row).success` alone checks whether a write matched a row.
  if (row === null || reads.data.length === 0 || !answers.every(({ value }) => !value || isNoRows(value))) return null;
  const missing = row.type !== "AwaitExpression" || hasUndefinedCheck(row, source) ? undefined : null;
  const matchesAbsence = (absentAnswers: readonly Answer[]): boolean =>
    absentAnswers.every(({ value }) => value === FALLS_ON || answers.some((answer) => isSame(answer.value, value)));
  if (!matchesAbsence(follow([row], missing, [], source, null)) ||
    (row.type !== "AwaitExpression" && hasDistinctEmptyListGuard(row, answers, source))) {
    return null;
  }
  return { messageId: "hiddenRow", data: { absent: missing === null ? "nullable" : "optional", missing: String(missing) } };
}

function hasUndefinedCheck(row: Node, source: SourceCode): boolean {
  return (constantReads(row, source) ?? []).some((id) => {
    const parent = parentOf(outerExpression(id));
    if (parent?.type !== "BinaryExpression") return false;
    const other = unwrapExpression(parent.left === outerExpression(id) ? parent.right : parent.left);
    return other.type === "Identifier" && other.name === "undefined";
  });
}

function hasDistinctEmptyListGuard(row: Node, answers: readonly Answer[], source: SourceCode): boolean {
  const listExpr = row.type === "MemberExpression" ? row.object : receiverOf(row);
  if (listExpr === null) return false;
  const lengths = lengthReadsOf(listExpr, source);
  if (lengths.length === 0) return false;
  return !follow(lengths, 0, [], source, null).every(({ value }) => value === FALLS_ON || answers.some((answer) => isSame(answer.value, value)));
}

function oneRow(input: Node, source: SourceCode): Node | null {
  // The `await ….first()` or `results.at(0)` behind the input. A column name would give a cell.
  const row = behindConstants(input, source);
  if (row.type !== "AwaitExpression") return isFirstOf(row) && isRowList(row.type === "MemberExpression" ? row.object : receiverOf(row) ?? row, source) ? row : null;
  const read = behindConstants(row.argument, source);
  if (read.type !== "CallExpression" || calleeName(read) !== "first" || read.arguments.length > 0) return null;
  const sql = readOf(read, source, (node) => selectIn(node, source) ?? writeIn(node, source));
  return sql === null || givesOneResult(sql) ? null : row;
}

function isFirstOf(node: Node): boolean {
  const index = node.type === "MemberExpression" && node.computed ? node.property : node.type === "CallExpression" && calleeName(node) === "at" ? node.arguments[0] : null;
  return staticValue(index)?.value === 0;
}

function givesOneResult(sql: string): boolean {
  // `SELECT COUNT(*) …` and `SELECT EXISTS (…)`, which has no FROM of its own.
  let outer = sql;
  for (let inner = ""; inner !== outer;) {
    inner = outer;
    outer = inner.replaceAll(/\([^()]*\)/gu, "");
  }
  return isAggregate(sql) || /^\s*SELECT\b/u.test(sql) && !FROM.test(outer);
}

function cannotFail(call: ESTree.CallExpression, source: SourceCode): boolean {
  // `z.object({ seq: z.number() })`: a typed column doesn't break that.
  const callee = unwrapExpression(call.callee);
  const schema = zodFactory(callee, source) === "safeParse" ? call.arguments[0] : callee.type === "MemberExpression" ? callee.object : undefined;
  const isBare = (node: Node | undefined, factories: ReadonlySet<string>): ESTree.CallExpression | null => {
    const chain = node === undefined ? null : zodSchemaChain(initializerOf(node, source), source);
    return chain !== null && factories.has(chain.factory) && chain.methods.every(({ name }) => ABSENCE.has(name)) ? chain.base : null;
  };
  const object = isBare(schema, new Set(["object"]));
  const [column, ...others] = object === null ? [] : zodObjectShape(object, source)?.properties ?? [];
  return column?.type === "Property" && others.length === 0 && isBare(column.value, BARE_COLUMNS) !== null;
}

function writeIn(node: Node, source: SourceCode): string | null {
  const text = queryText(node, source);
  const sql = stripSqlNoise(text);
  return WRITE.test(sql) && !OTHER_SOURCE.test(text) ? sql : null;
}

type RowListUse = ESTree.CallExpression | ESTree.ForOfStatement;

function rowListUse(input: Node, source: SourceCode): RowListUse | null {
  // The `rows.flatMap((row) => …)` or `for (const row of rows)` that gives the input, when a query gave the rows.
  const name = variableOf(behindConstants(input, source), source)?.defs[0]?.name;
  const holder = name === undefined ? null : parentOf(name);
  const isCallback = holder !== null && isFunction(holder) && holder.params[0] === name;
  const declaration = holder?.type === "VariableDeclarator" && holder.id === name ? parentOf(holder) : null;
  const use = isCallback ? parentOf(holder) : declaration === null ? null : parentOf(declaration);
  const listUse = use?.type === "CallExpression" && isCallback ? use : use?.type === "ForOfStatement" && use.left === declaration ? use : null;
  return listUse !== null && isRowList(rowsOf(listUse), source) ? listUse : null;
}

function rowsOf(use: RowListUse): Node {
  return use.type === "ForOfStatement" ? use.right : receiverOf(use) ?? use;
}

function isRowList(rows: Node, source: SourceCode): boolean {
  const seen = new Set<Node>();
  let node: Node | null = rowListInit(rows, source);
  while (node !== null && !seen.has(node)) {
    seen.add(node);
    if (node.type === "AwaitExpression") node = rowListInit(node.argument, source);
    else if (node.type === "MemberExpression" && ROW_LIST.test(getPropertyName(node) ?? "")) node = rowListInit(node.object, source);
    else if (node.type === "Identifier") node = rowListInit(node, source);
  }
  if (node === null || (node.type === "CallExpression" && calleeName(node) === "first")) return false;
  const sql = readOf(node, source);
  return sql !== null && !givesOneResult(sql);
}

function rowListInit(node: Node, source: SourceCode): Node | null {
  const unwrapped = unwrapExpression(node);
  if (unwrapped.type !== "Identifier") return unwrapped;
  const def = variableOf(unwrapped, source)?.defs[0];
  if (def?.type !== "Variable" || def.node.type !== "VariableDeclarator" || def.node.init === null || def.parent?.type !== "VariableDeclaration" || def.parent.kind !== "const") return unwrapped;
  if (def.node.id.type === "Identifier") return unwrapExpression(def.node.init);
  if (def.node.id.type === "ObjectPattern") {
    const matched = def.node.id.properties.find((prop) => prop.type === "Property" && prop.value === def.name);
    return matched !== undefined && ROW_LIST.test(getPropertyName(matched) ?? "") ? unwrapExpression(def.node.init) : null;
  }
  return null;
}

function dropsRow({ node, value }: Answer, list: RowListUse): boolean {
  if (list.type === "ForOfStatement") return value === DROPPED && (node === list.body || parentOf(node) === list.body);
  const [callback] = list.arguments;
  if (node !== callback && (node.type !== "ReturnStatement" || enclosingFunction(node) !== callback)) return false;
  const method = calleeName(list);
  if (method === "map") {
    const next = parentOf(list);
    if (value != null || next?.type !== "MemberExpression" || getPropertyName(next) !== "filter") return false;
    const filterCall = parentOf(next);
    return filterCall?.type === "CallExpression" && filterCall.callee === next && isPurePresenceFilter(filterCall.arguments[0]);
  }
  return method === "flatMap" ? isNoRows(value) : method === "filter" && !value;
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

function countsRows(list: RowListUse, source: SourceCode): boolean {
  // `results.length - tickets.length`, `out.size < results.length`, or `okCount < res.results.length` tells how many rows were dropped.
  return lengthReadsOf(rowsOf(list), source).some((length) => {
    const parent = parentOf(length);
    if (parent?.type !== "BinaryExpression") return false;
    const other = parent.left === length ? parent.right : parent.left;
    return staticValue(other)?.value !== 0;
  });
}

function isCache(call: ESTree.CallExpression, source: SourceCode): boolean {
  // A cache may always miss.
  if (CACHE.test(source.getText(call.callee))) return true;
  for (let owner = parentOf(call); owner !== null; owner = parentOf(owner)) {
    if (isFunction(owner) && CACHE.test(nameOf(owner, source)) || owner.type === "ClassDeclaration" && CACHE.test(owner.id?.name ?? "")) return true;
  }
  return false;
}

function resultReads(call: ESTree.CallExpression, source: SourceCode): { readonly data: Node[]; readonly success: Node[] } | null {
  // Each `.success` and `.data` of the result, or null when other code sees the result or its error.
  const reads: { data: Node[]; success: Node[] } = { data: [], success: [] };
  for (const result of constantReads(call, source) ?? [call]) {
    const holder = outerExpression(result);
    const member = parentOf(holder);
    if (member?.type === "VariableDeclarator" && member.id.type === "ObjectPattern" && member.id.properties.every((property) => getPropertyName(property) === "data")) {
      reads.data.push(member);
      continue;
    }
    const name = member?.type === "MemberExpression" && member.object === holder ? getPropertyName(member) : null;
    if (member === null || name !== "data" && name !== "success") return null;
    reads[name].push(member);
  }
  return reads;
}

function constantReads(value: Node, source: SourceCode): Identifier[] | null {
  // The uses of the constant that holds the value.
  const holder = outerExpression(value);
  const declarator = parentOf(holder);
  if (declarator?.type !== "VariableDeclarator" || declarator.init !== holder || !isConstDeclaration(parentOf(declarator))) return null;
  const variable: TsVariable | null = variableOf(declarator.id, source);
  return variable?.references.filter((reference) => !reference.isWrite() && !typeOnlyReference(reference)).map(({ identifier }) => identifier) ?? null;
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
    if (parent.type === "IfStatement") answers.push({ read, ...exitOf(parent, value) });
    else if (ENDS.has(parent.type)) answers.push({ read, node: parent, value: answersCaller(parent, list) ? value : OTHER });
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
  // `row?.a.b()` is undefined as a whole, but `row.a` throws or doesn't run.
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
