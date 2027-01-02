/** @fileoverview _no-row-return — whether a `catch` answers a failed SQL read with the value that also means "no row". */

import type { ESTree, Node, SourceCode, TsVariable } from "../types.js";
import { contains, forEachAstChild, isErasedExpression, isFunction, parentOf, unwrapChain } from "../utils/ast.js";
import { initializerOf, queryText, receiverOf } from "../utils/sql-query.js";
import { calleeName, variableOf } from "../utils/sql-transaction.js";
import { stripSqlNoise } from "../utils/sql.js";
import { binary, getPropertyName, shortCircuits, staticValue } from "../utils/static-string.js";
import { COMPARISON_OPERATOR } from "../utils/syntax-kinds.js";

/** One SELECT in capitals, so that prose is no query. */
export const READ = /^\s*SELECT\b[^;]*\bFROM\b[^;]*;?\s*$/u;
/** A function or a lock may write. A cache may be missing like its row, and so may a table before the first migration. */
export const OTHER_SOURCE = /\bFROM\s+[\w."`[\]]*(?:cache|migration|pg_|schema|sqlite_)|\bFROM\s+(?!(?:json_each|json_tree)\s*\()[\w."`[\]]+\s*\(|schema_?version|\bFOR\s+(?:NO\s+KEY\s+)?(?:SHARE|UPDATE)\b|\b(?:nextval|pg_\w+|setval)\s*\(/iu;
/** Without groups these give a row even when nothing matches. */
const SELECT_START = /^\s*SELECT\b/u;
const AGGREGATE_FN = /\b(?:avg|bool_\w+|count|exists|\w*group_\w+|max|min|sum|total|\w+_agg)\s*\(/iu;
const OUTER_FROM = /\bFROM\b/iu;
const SUBQUERY_OPEN = /\s*(?:SELECT|WITH)\b/iuy;
const NESTED = /\(\s*SELECT\b/iu;
const GROUPED = /\b(?:GROUP\s+BY|HAVING|OVER)\b/iu;
/** The one column of such a row, which holds 0 or null when nothing matches. */
const ONE_AGGREGATE = /^\s*SELECT\s+(?:(?<zero>COUNT\s*\([^()]*\)|COALESCE\s*\(\s*(?:MAX|MIN|SUM)\s*\([^(),]*\)\s*,\s*0\s*\))|(?:AVG|MAX|MIN|SUM)\s*\([^(),]*\))\s+AS\s+(?<name>\w+)\s+FROM\b/iu;
const HANDLES_FAILURE = /^(?:catch|finally|then)$/u;
const PARSES_ROWS = /^(?:(?:map|parse|to)\w*Rows|rowsOf)$/u;
const PROBE_NAME = /^(?:ping|probe)|cached?|health|probe$|status/iu;
const LEAVES: ReadonlySet<Node["type"]> = new Set(["AwaitExpression", "BreakStatement", "CallExpression", "ContinueStatement", "ReturnStatement", "ThrowStatement", "YieldExpression"]);
export const DIRECTIVE = /^\s*(?:eslint|oxlint)-/u;

/** A JSDoc contract that names the failure. */
const NAMES_FAILURE = /\b(?:best.effort|errors?|fail(?:s|ed|ing|ures?)?|outages?|throws?|unavailable|unreachable)\b/iu;

type FunctionNode = ESTree.Function | ESTree.ArrowFunctionExpression;
/** What the function returns, or null when it goes on. */
type Exit = { readonly value: unknown } | null;
/** No row, no rows, a driver's object that holds no rows, or something unknown. */
type Reply = Map<string, unknown> | symbol | readonly [] | null;

/** The `return` of a catch that gives no reason and no trace, when the function returns the same without a row. */
export function noRowReturn(node: ESTree.CatchClause, fn: FunctionNode, source: SourceCode): ESTree.ReturnStatement | null {
  const [last] = node.body.body;
  const attempt = parentOf(node);
  if (last?.type !== "ReturnStatement" || last.argument === null || attempt?.type !== "TryStatement" || attempt.finalizer !== null ||
    hasReason(attempt, node, source) || documentsFailure(fn, source) || PROBE_NAME.test(nameOf(fn, source)) || !onlyReads(attempt.block, source)) return null;
  const answer = new NoRowRun(attempt, source).valueOf(last.argument);
  return isEmptyAnswer(answer) && isSame(new NoRowRun(attempt, source).result(), answer) ? last : null;
}

/** A comment above the `try`, above its first statement, in the catch or behind its closing brace. */
function hasReason(attempt: ESTree.TryStatement, handler: ESTree.CatchClause, source: SourceCode): boolean {
  const [first] = attempt.block.body;
  const behind = source.getCommentsAfter(attempt).filter(({ loc }) => loc.start.line === attempt.loc.end.line);
  return [...source.getCommentsBefore(attempt), ...first === undefined ? [] : source.getCommentsBefore(first), ...source.getCommentsInside(handler), ...behind]
    .some(({ value }) => !DIRECTIVE.test(value));
}

export function documentsFailure(fn: FunctionNode, source: SourceCode, failure = NAMES_FAILURE): boolean {
  let holder: Node = fn;
  for (let parent = parentOf(holder); parent !== null && !/^(?:BlockStatement|ClassBody|ObjectExpression|Program)$/u.test(parent.type); parent = parentOf(holder)) holder = parent;
  return source.getCommentsBefore(holder).some(({ value }) => failure.test(value) && !DIRECTIVE.test(value));
}

/** `this.state = row ? "ready" : "missing"` tells the caller what happened. */
function setsState(node: Node): boolean {
  const target = node.type === "AssignmentExpression" ? node.left : node.type === "UpdateExpression" ? node.argument : null;
  return target?.type === "MemberExpression";
}

/** A filled value can name the failure or be a default, `false` is an answer, and lists are reported without a look at the read. */
function isEmptyAnswer(value: unknown): boolean {
  return value == null || value === 0 || value instanceof Map && [...value.values()].every((leaf) => leaf === "" || isNoRows(leaf) || isEmptyAnswer(leaf));
}

export function isSame(left: unknown, right: unknown): boolean {
  if (left instanceof Map && right instanceof Map) return left.size === right.size && [...left].every(([key, leaf]) => right.has(key) && isSame(leaf, right.get(key)));
  return left === right || isNoRows(left) && isNoRows(right);
}

/** The name that a function gets, also through `cache(async () => …)`. */
export function nameOf(fn: FunctionNode, source: SourceCode): string {
  if (fn.type !== "ArrowFunctionExpression" && fn.id !== null) return fn.id.name;
  let holder = parentOf(fn);
  while (holder !== null && (holder.type === "CallExpression" || isErasedExpression(holder))) holder = parentOf(holder);
  if (holder?.type === "VariableDeclarator") return holder.id.type === "Identifier" ? holder.id.name : "";
  const name = holder?.type === "AssignmentExpression" ? holder.left : holder !== null && "key" in holder ? holder.key : null;
  return name === null ? "" : /\w*(?=\W*$)/u.exec(source.getText(name))?.[0] ?? "";
}

/** Whether the block awaits SQL reads and nothing else, such as a write, where null may mean "not saved". */
function onlyReads(block: Node, source: SourceCode): boolean {
  const awaits = [...nodesIn(block, source)].filter((node) => node.type === "AwaitExpression");
  return awaits.length > 0 && !awaits.some(({ argument }) => isUnknown(emptyResult(argument, source)));
}

/** Iterative, because a generated chain can be longer than the stack allows. */
function* nodesIn(root: Node, source: SourceCode, enters = (node: Node): boolean => !isFunction(node)): Generator<Node> {
  const pending = [root];
  for (let node = pending.pop(); node !== undefined; node = pending.pop()) {
    yield node;
    if (enters(node)) forEachAstChild(node, source.visitorKeys, (child) => { pending.push(child); });
  }
}

/** What a SQL read gives when no row matches. */
function emptyResult(work: Node, source: SourceCode): Reply {
  const outer = initializerOf(work, source);
  const sql = readOf(outer, source);
  if (sql === null) return unknown();
  const isOneRow = outer.type === "CallExpression" && calleeName(outer) === "first";
  if (isAggregate(sql) || !OUTER_FROM.test(stripSubqueries(sql))) return isOneRow ? aggregateRow(sql) : unknown();
  return isOneRow ? null : outer.type === "TaggedTemplateExpression" ? [] : new Map([["results", []], ["rows", []]]);
}

export function stripSubqueries(sql: string): string {
  const parts: string[] = [];
  let skipDepth = 0;
  for (let i = 0; i < sql.length; i++) {
    const ch = sql[i] ?? "";
    if (skipDepth > 0) {
      if (ch === "(") skipDepth++;
      else if (ch === ")") {
        skipDepth--;
        if (skipDepth === 0) parts.push(")");
      }
      continue;
    }
    parts.push(ch);
    if (ch === "(") {
      SUBQUERY_OPEN.lastIndex = i + 1;
      if (SUBQUERY_OPEN.test(sql)) skipDepth = 1;
    }
  }
  return parts.join("");
}

export function isAggregate(sql: string): boolean {
  const outer = stripSubqueries(sql);
  const fromAt = outer.search(OUTER_FROM);
  if (fromAt === -1) return false;
  const head = outer.slice(0, fromAt);
  return SELECT_START.test(head) && AGGREGATE_FN.test(head) && !GROUPED.test(outer);
}

/** The SELECT that a call or a tag runs. */
export function readOf(outer: Node, source: SourceCode, queryIn = selectIn): string | null {
  const seen = new Set<Node>();
  let call: Node | null = outer;
  while (call?.type === "CallExpression" && !seen.has(call) && !HANDLES_FAILURE.test(calleeName(call) ?? "")) {
    seen.add(call);
    const sql = call.arguments.map((argument) => queryIn(argument, source)).find((text) => text !== null);
    if (sql !== undefined) return sql;
    const receiver = receiverOf(call);
    call = receiver === null ? null : initializerOf(receiver, source);
  }
  return outer.type === "TaggedTemplateExpression" ? queryIn(outer, source) : null;
}

export function selectIn(node: Node, source: SourceCode): string | null {
  const text = queryText(node, source);
  const sql = stripSqlNoise(text);
  return READ.test(sql) && !OTHER_SOURCE.test(text) ? sql : null;
}

/** The row of `SELECT MAX(seq) AS last FROM …` when nothing matches. */
function aggregateRow(sql: string): Reply {
  if (NESTED.test(sql)) return unknown();
  const { name, zero } = ONE_AGGREGATE.exec(sql)?.groups ?? {};
  return name === undefined ? unknown() : new Map([[name, zero === undefined ? null : 0]]);
}

/** Follows a function from its `try` as if no row was found. What can't be known is a symbol, which equals nothing. */
class NoRowRun {
  readonly #attempt: ESTree.TryStatement;
  readonly #source: SourceCode;
  readonly #values = new Map<TsVariable, unknown>();
  readonly #forgotten = new Set<Node>();

  constructor(attempt: ESTree.TryStatement, source: SourceCode) {
    this.#attempt = attempt;
    this.#source = source;
  }

  /** What the function returns, also after a `try` that is a statement of its body. */
  result(): unknown {
    const { block } = this.#attempt;
    const list = parentOf(this.#attempt);
    const exit = this.#run(block);
    if (exit !== null) return exit.value;
    if (list?.type !== "BlockStatement" || !isFunction(parentOf(list) ?? list)) return unknown();
    return this.#runAll(list.body.slice(list.body.indexOf(this.#attempt) + 1))?.value;
  }

  valueOf(input: Node): unknown {
    const node = unwrapChain(input);
    switch (node.type) {
      case "Literal":
        return staticValue(node)?.value;
      case "Identifier":
        return this.#variable(node, node.name);
      case "ArrayExpression":
        if (node.elements.length === 0) return [];
        break;
      case "ObjectExpression":
        return this.#object(node);
      case "ConditionalExpression":
      case "LogicalExpression": {
        const test = this.valueOf(node.type === "ConditionalExpression" ? node.test : node.left);
        if (isUnknown(test)) break;
        if (node.type === "ConditionalExpression") return this.valueOf(test ? node.consequent : node.alternate);
        return shortCircuits(node.operator, test) ? test : this.valueOf(node.right);
      }
      case "UnaryExpression": {
        const value = this.valueOf(node.argument);
        return node.operator === "!" && !isUnknown(value) ? !value : unknown();
      }
      case "BinaryExpression":
        return compared(node.operator, this.valueOf(node.left), this.valueOf(node.right));
      case "MemberExpression":
        return this.#member(node);
      case "AwaitExpression":
      case "CallExpression":
        return this.#call(node);
      case "AssignmentExpression": {
        const value = node.operator === "=" ? this.valueOf(node.right) : unknown();
        this.#bind(node.left, value);
        return value;
      }
      default:
    }
    this.#forget(node);
    return unknown();
  }

  #variable(node: Node, name: string): unknown {
    const variable = variableOf(node, this.#source);
    if (variable !== null && this.#values.has(variable)) return this.#values.get(variable);
    return name === "undefined" && (variable === null || variable.defs.length === 0) ? undefined : unknown();
  }

  #runAll(statements: readonly Node[]): Exit {
    for (const statement of statements) {
      const exit = this.#run(statement);
      if (exit !== null) return exit;
    }
    return null;
  }

  #run(node: Node): Exit {
    switch (node.type) {
      case "BlockStatement":
        return this.#runAll(node.body);
      case "ReturnStatement":
        return { value: node.argument === null ? undefined : this.valueOf(node.argument) };
      case "ExpressionStatement":
        return (isUnknown(this.valueOf(node.expression)) || setsState(unwrapChain(node.expression))) && this.#mayLeave(node) ? { value: unknown() } : null;
      case "VariableDeclaration":
        for (const { id, init } of node.declarations) this.#bind(id, init === null ? undefined : this.valueOf(init));
        return null;
      case "IfStatement": {
        const test = this.valueOf(node.test);
        if (isUnknown(test)) break;
        const branch = test ? node.consequent : node.alternate;
        return branch === null ? null : this.#run(branch);
      }
      default:
    }
    this.#forget(node);
    return this.#mayLeave(node) ? { value: unknown() } : null;
  }

  /** Also a call such as `notFound()` may throw, or add the row that is missing. */
  #mayLeave(statement: Node): boolean {
    return [...nodesIn(statement, this.#source)].some((node) => LEAVES.has(node.type) || setsState(node));
  }

  /** Code that is not followed may write its variables and change the objects that it is given. */
  #forget(root: Node): void {
    const isNew = (node: Node): boolean => this.#forgotten.size < this.#forgotten.add(node).size;
    for (const node of nodesIn(root, this.#source, isNew)) {
      if (node.type === "AssignmentExpression") this.#bind(node.left, unknown());
      else if (node.type === "UpdateExpression") this.#bind(node.argument, unknown());
      else if (node.type === "Identifier" && !isPrimitive(this.#variable(node, node.name))) this.#bind(node, unknown());
    }
  }

  #bind(target: Node, value: unknown): void {
    switch (target.type) {
      case "Identifier": {
        const variable = variableOf(target, this.#source);
        if (variable !== null) this.#values.set(variable, value);
        return;
      }
      case "ArrayPattern":
        for (const element of target.elements) if (element !== null) this.#bind(element, isNoRows(value) ? undefined : unknown());
        return;
      case "ObjectPattern":
        for (const property of target.properties) {
          this.#bind(property.type === "RestElement" ? property : property.value, propertyOf(value, getPropertyName(property)));
        }
        return;
      default:
        forEachAstChild(target, this.#source.visitorKeys, (child) => this.#bind(child, unknown()));
    }
  }

  #object(node: ESTree.ObjectExpression): Map<string, unknown> | symbol {
    const leaves = new Map<string, unknown>();
    for (const property of node.properties) {
      const name = property.type === "Property" ? getPropertyName(property) : null;
      const leaf = property.type === "Property" ? this.valueOf(property.value) : unknown();
      if (name === null || !isPrimitive(leaf) && !isNoRows(leaf)) return unknown();
      leaves.set(name, leaf);
    }
    return leaves;
  }

  #member(node: ESTree.MemberExpression): unknown {
    const owner = this.valueOf(node.object);
    return owner == null ? absent(node) : propertyOf(owner, getPropertyName(node));
  }

  #call(node: ESTree.AwaitExpression | ESTree.CallExpression): Reply | undefined {
    // Only a failure inside the `try` reaches the catch.
    if (node.type === "AwaitExpression") return contains(this.#attempt.block, node) ? emptyResult(node.argument, this.#source) : unknown();
    const name = calleeName(node) ?? "";
    const receiver = receiverOf(node);
    const owner = receiver === null ? unknown() : this.valueOf(receiver);
    if (owner == null) return absent(node);
    if (isNoRows(owner) && (name === "at" || name === "find")) return undefined;
    if (receiver === null && PARSES_ROWS.test(name) && node.arguments.some((argument) => isNoRows(this.valueOf(argument)))) return [];
    this.#forget(node);
    return unknown();
  }
}

/** `row?.a.b` ends early without a row; `row.a` throws. */
function absent(node: Node): symbol | undefined {
  for (let link = node; link.type === "MemberExpression" || link.type === "CallExpression"; link = link.type === "MemberExpression" ? link.object : link.callee) {
    if (link.optional) return undefined;
  }
  return unknown();
}

export function compared(operator: ESTree.BinaryExpression["operator"], left: unknown, right: unknown): boolean | symbol {
  return COMPARISON_OPERATOR.test(operator) && isPrimitive(left) && isPrimitive(right) ? binary(operator, left, right)?.value === true : unknown();
}

function propertyOf(owner: unknown, name: string | null): unknown {
  if (name === null) return unknown();
  if (isNoRows(owner)) return name === "length" ? 0 : /^\d+$/u.test(name) ? undefined : unknown();
  return owner instanceof Map && owner.has(name) ? owner.get(name) : unknown();
}

function unknown(): symbol {
  return Symbol("unknown");
}

export function isUnknown(value: unknown): boolean {
  return typeof value === "symbol";
}

export function isNoRows(value: unknown): boolean {
  return Array.isArray(value) && value.length === 0;
}

function isPrimitive(value: unknown): boolean {
  return value === null || typeof value !== "object" && !isUnknown(value);
}
