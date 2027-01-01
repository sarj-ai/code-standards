/** @fileoverview no-split-sql-writes — report SQL writes in one block that are awaited, and so committed, one by one. */

import { defineRule, type ESTree, type Node, type SourceCode } from "../types.js";
import { forEachAstChild, isErasedExpression, isFunction, parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { type Place, writtenPlaces } from "../utils/loop-flow.js";
import { isGeneratedFile, isTestFile, scopedFilename } from "../utils/paths.js";
import { calleeName, fieldTypeOf, isTransaction, opensTransaction, variableOf } from "../utils/sql-transaction.js";
import { sqlTextOf, stripSqlNoise } from "../utils/sql.js";

const NAME = "no-split-sql-writes";

const WRITE = /^\s*(?:WITH\b.+?\b)?(?:(?:INSERT|REPLACE)\s+(?:\w+\s+){0,2}INTO\b|DELETE\s+FROM\b|UPDATE\b(?:(?!\bSET\b).)+\bSET\b[^=?]*[=?])/isu;
/** Pruning old rows (`WHERE expires_at < ?`, `WHERE id NOT IN (SELECT … LIMIT ?)`), which may fail alone. */
const SWEEP = /^\s*DELETE\s+FROM\b.*?(?:<(?!>)|\bNOT\s+IN\s*\(\s*SELECT\b.*\bLIMIT\b)/isu;
/** An insert that keeps an existing row and then an update of the same table. */
const ENSURED_UPDATE = /^\s*INSERT\b(?=\s+(?:OR\s+)?IGNORE\b|.*\bDO\s+NOTHING\b).*?\bINTO\s+([\w.]+)(?![\w.]).*;\s*UPDATE\s+\1\s/isu;
const QUOTED_NAME = /(["`])(\w+)\1/gu;
const BEGIN = /^\s*(?:BEGIN|START\s+TRANSACTION)(?:\s+(?:DEFERRED|IMMEDIATE|EXCLUSIVE|TRANSACTION|WORK|ISOLATION|READ|CONCURRENT|TRAN|WITH)\b.*)?\s*(?:;.*)?$/isu;
/** Functions that open a transaction and keep it for the callback, besides those of `opensTransaction`. */
const RUNS_IN_TRANSACTION = /^(?:atomic$|runInTransaction|tx$|withTransaction)/u;
const MANAGES_TRANSACTION = /^(?:beginTransaction|commit|startTransaction)$/u;
const D1_RUN = /^(?:all|first|raw|run)$/u;
const TAKES_SQL = /^(?:exec|execute|query|run)$/u;
const TAKES_BEGIN = /^(?:exec|execute|prepare|query|run|unsafe)$/u;
const SETUP_PATH = /(?:(?<![A-Za-z])(?:init|migrat|seed)|Init|Migrat|Seed)(?:s|e|ers?|ing|ions?|ors?)?(?![a-z])/u;

interface Write {
  readonly node: ESTree.AwaitExpression;
  readonly handle: Node;
  readonly sql: string;
  readonly statement: Node;
  /** What the result is stored in, or null when the statement itself does something with it. */
  readonly result: ReadonlySet<Place> | null;
}

export default defineRule({
  meta: {
    type: "problem",
    docs: { description: "Send SQL writes that belong together as one batch or transaction.", url: docsUrl(NAME) },
    schema: [],
    messages: {
      splitWrites: "Each of these SQL writes commits alone, so a failure between them leaves half of the change. Send them together: `batch([...])` on D1, a transaction elsewhere.",
    },
  },
  createOnce(context) {
    const lists = new Map<Node, Map<Node, Write>>();
    return {
      before() {
        lists.clear();
        const path = { filename: context.filename, cwd: context.cwd };
        return !isTestFile(path, ["fixtureTree"]) && !SETUP_PATH.test(scopedFilename(path)) && !isGeneratedFile(path, context.sourceCode.text);
      },
      AwaitExpression(node) {
        const write = writeOf(node, context.sourceCode);
        const list = write === null ? null : parentOf(write.statement);
        if (write === null || list === null) return;
        const writes = lists.get(list) ?? new Map<Node, Write>();
        lists.set(list, writes.set(write.statement, write));
      },
      "Program:exit"() {
        for (const [list, writes] of lists) {
          for (const { handle, node } of splitWrites(list, writes, context.sourceCode)) {
            if (!isInTransaction(list, handle, context.sourceCode)) context.report({ node, messageId: "splitWrites" });
          }
        }
      },
    };
  },
});

/** The second write of every run of writes that nothing separates. */
function* splitWrites(list: Node, writes: ReadonlyMap<Node, Write>, source: SourceCode): Generator<Write> {
  let run: Write[] = [];
  for (const statement of statementsIn(list)) {
    const write = writes.get(statement);
    if (interrupts(statement, source, write) || run.some(({ result }) => result === null || isUsedIn(statement, result))) run = [];
    if (write === undefined) continue;
    const [first] = run;
    if (first !== undefined && (source.getText(first.handle) !== source.getText(write.handle) || ENSURED_UPDATE.test(`${first.sql};${write.sql}`))) run = [];
    run.push(write);
    if (run.length === 2) yield write;
  }
}

/** Whether the statement waits for something other than its own write, or may leave the list. */
function interrupts(node: Node, source: SourceCode, write?: Write): boolean {
  switch (node.type) {
    case "AwaitExpression":
      if (node !== write?.node) return true;
      break;
    case "ReturnStatement":
      if (node !== write?.statement) return true;
      break;
    case "ForOfStatement":
      if (node.await) return true;
      break;
    case "VariableDeclaration":
      if (node.kind === "await using") return true;
      break;
    case "BreakStatement":
    case "ContinueStatement":
    case "ThrowStatement":
    case "YieldExpression":
      return true;
    default:
  }
  return !isFunction(node) && forEachAstChild(node, source.visitorKeys, (child) => interrupts(child, source, write));
}

function isUsedIn(statement: Node, result: ReadonlySet<Place>): boolean {
  return [...result].some((place) => typeof place === "string" || place.references.some(({ identifier }) =>
    identifier.range[0] >= statement.range[0] && identifier.range[1] <= statement.range[1]));
}

/** `await db.prepare(sql).bind(id).run()`, `await sql\`…\`` or `await db.query(sql)` as a statement of its own, when it writes outside a transaction. */
function writeOf(node: ESTree.AwaitExpression, source: SourceCode): Write | null {
  const query = queryOf(node.argument, source);
  const place = query === null ? null : placeOf(node, source);
  return query === null || place === null || isOpenTransaction(query.handle, place.statement, source)
    ? null : { node, ...query, ...place };
}

/** The awaited write and the database that runs it. */
function queryOf(awaited: Node, source: SourceCode): Pick<Write, "handle" | "sql"> | null {
  const node = withoutChain(awaited);
  const direct = (handle: Node, sql: string | null): ReturnType<typeof queryOf> => sql === null || isFromParameter(handle, source) ? null : { handle, sql };
  if (node.type === "TaggedTemplateExpression") return direct(node.tag, writtenSql(node, source));
  const receiver = receiverOf(node);
  if (receiver === null || node.type !== "CallExpression") return null;
  const name = calleeName(node) ?? "";
  const sql = TAKES_SQL.test(name) ? writtenSql(node.arguments[0], source) : null;
  if (sql !== null) return direct(receiver, sql);
  if (!D1_RUN.test(name)) return null;
  let statement = initializerOf(receiver, source);
  if (statement.type === "CallExpression" && calleeName(statement) === "bind") statement = initializerOf(receiverOf(statement) ?? statement, source);
  if (statement.type !== "CallExpression" || calleeName(statement) !== "prepare") return null;
  const handle = receiverOf(statement);
  const prepared = writtenSql(statement.arguments[0], source);
  return handle === null || prepared === null ? null : { handle, sql: prepared };
}

/** The SQL without its values and comments, when it is a write that has to succeed together with others. */
function writtenSql(node: Node | undefined, source: SourceCode): string | null {
  const sql = node === undefined ? "" : stripSqlNoise(textOf(node, source).replaceAll(QUOTED_NAME, "$2"));
  return WRITE.test(sql) && !SWEEP.test(sql) ? sql : null;
}

/** The text of the SQL, also from constants and with `?` for each part that is not known. */
function textOf(node: Node, source: SourceCode, seen = new Set<Node>()): string {
  const value = initializerOf(node, source);
  if (seen.has(value)) return "?";
  seen.add(value);
  return value.type === "BinaryExpression"
    ? textOf(value.left, source, seen) + textOf(value.right, source, seen) : sqlTextOf(value) ?? "?";
}

/** The value of a constant, or the node itself. */
function initializerOf(node: Node, source: SourceCode): Node {
  const definition = variableOf(node, source)?.defs[0];
  return definition?.type === "Variable" && definition.node.type === "VariableDeclarator" && definition.node.init !== null &&
    definition.parent?.type === "VariableDeclaration" && definition.parent.kind === "const"
    ? withoutChain(definition.node.init) : withoutChain(node);
}

/** The statement that holds the `await` and what it does with the result, when the `await` always runs. */
function placeOf(node: Node, source: SourceCode): Pick<Write, "result" | "statement"> | null {
  let child = node;
  let isDirect = true;
  const resultIn = (target?: Node): Write["result"] => !isDirect ? null : target === undefined ? new Set() : writtenPlaces(target, source);
  for (let parent = parentOf(child); parent !== null; child = parent, parent = parentOf(parent)) {
    switch (parent.type) {
      case "ExpressionStatement":
      case "ReturnStatement":
        return { statement: parent, result: child.type === "AssignmentExpression" ? resultIn(child.left) : resultIn() };
      case "VariableDeclarator": {
        const statement = parentOf(parent);
        return statement?.type === "VariableDeclaration" && statement.declarations.length === 1 ? { statement, result: resultIn(parent.id) } : null;
      }
      case "ArrayExpression":
      case "CallExpression":
      case "ObjectExpression":
      case "Property":
        isDirect = false;
        break;
      case "AssignmentExpression":
      case "ChainExpression":
      case "MemberExpression":
        break;
      default:
        if (!isErasedExpression(parent)) return null;
    }
  }
  return null;
}

/** The caller may have opened a transaction on a handle that it passes in. */
function isFromParameter(handle: Node, source: SourceCode): boolean {
  let root = withoutChain(handle);
  while (root.type === "MemberExpression") root = withoutChain(root.object);
  const choices = choicesOf(root);
  if (choices.length > 1) return choices.some((choice) => isFromParameter(choice, source));
  const definition = variableOf(root, source)?.defs[0];
  return definition?.type === "Parameter" || definition?.node.type === "VariableDeclarator" && definition.node.init !== null &&
    definition.node.init.range[1] < handle.range[0] && isFromParameter(definition.node.init, source);
}

/** `tx` and `pool` in `tx ?? pool` and `tx ? tx : pool`, or the node itself. */
function choicesOf(node: Node): readonly Node[] {
  const value = withoutChain(node);
  if (value.type === "LogicalExpression") return [value.left, value.right].flatMap(choicesOf);
  return value.type === "ConditionalExpression" ? [value.consequent, value.alternate].flatMap(choicesOf) : [value];
}

/** Whether the handle comes from a transaction, or from a connection that was checked out to open one. */
function isOpenTransaction(handle: Node, statement: Node, source: SourceCode): boolean {
  const root = rootOf(handle);
  const init = initializerOf(root, source);
  const call = init.type === "AwaitExpression" ? withoutChain(init.argument) : init;
  return [root, ...choicesOf(init)].some((value) => isTransaction(rootOf(value), statement, source)) || /\bTransactionSql\b/u.test(fieldTypeOf(root, source)) ||
    call.type === "CallExpression" && (opensTransaction(call) || call !== init && receiverOf(call) !== null && calleeName(call) === "connect");
}

/** Whether a function around the list is run in a transaction or manages one itself. */
function isInTransaction(list: Node, handle: Node, source: SourceCode): boolean {
  const database = source.getText(rootOf(handle));
  const manages = (node: Node): boolean => node.type === "TaggedTemplateExpression" && BEGIN.test(textOf(node, source)) ||
    node.type === "CallExpression" && managesTransaction(node, database, source) ||
    !isFunction(node) && forEachAstChild(node, source.visitorKeys, manages);
  for (let node: Node | null = list; node !== null; node = parentOf(node)) {
    const call = parentOf(node);
    if (forEachAstChild(node, source.visitorKeys, manages) ||
      call?.type === "CallExpression" && (opensTransaction(call) || RUNS_IN_TRANSACTION.test(calleeName(call) ?? ""))) return true;
  }
  return false;
}

/** `client.query("BEGIN")` on any client, and `database.beginTransaction()` or `database.commit()`. */
function managesTransaction(call: ESTree.CallExpression, database: string, source: SourceCode): boolean {
  const name = calleeName(call) ?? "";
  const [sql] = call.arguments;
  if (sql !== undefined && TAKES_BEGIN.test(name) && BEGIN.test(textOf(sql, source))) return true;
  const receiver = receiverOf(call);
  return receiver !== null && MANAGES_TRANSACTION.test(name) && source.getText(receiver) === database;
}

/** `transaction` in `transaction.request().input("id", id)`; `sql()` has no other root. */
function rootOf(handle: Node): Node {
  const receiver = receiverOf(handle);
  return receiver === null ? handle : rootOf(receiver);
}

function statementsIn(list: Node): readonly Node[] {
  return list.type === "BlockStatement" || list.type === "Program" ? list.body : list.type === "SwitchCase" ? list.consequent : [];
}

function receiverOf(call: Node): Node | null {
  const callee = call.type === "CallExpression" ? call.callee : null;
  return callee?.type === "MemberExpression" ? withoutChain(callee.object) : null;
}

function withoutChain(node: Node): Node {
  const value = unwrapExpression(node);
  return value.type === "ChainExpression" ? withoutChain(value.expression) : value;
}
