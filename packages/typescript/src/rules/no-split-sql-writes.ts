/** @fileoverview no-split-sql-writes — report SQL writes that belong together but are committed one by one. */

import { defineRule, type ESTree, type Node, type SourceCode } from "../types.js";
import { forEachAstChild, isErasedExpression, isFunction, parentOf, unwrapChain } from "../utils/ast.js";
import { excludeEachOther, factsOf } from "../utils/branch-facts.js";
import { docsUrl } from "../utils/docs-url.js";
import { isLoop, type Place, writtenPlaces } from "../utils/loop-flow.js";
import { isGeneratedFile, isTestFile, scopedFilename } from "../utils/paths.js";
import { initializerOf, queryText, receiverOf } from "../utils/sql-query.js";
import { calleeName, fieldTypeOf, isTransaction, opensTransaction, variableOf } from "../utils/sql-transaction.js";
import { stripSqlNoise } from "../utils/sql.js";

const NAME = "no-split-sql-writes";

const WRITE = /^\s*(?:WITH\b.+?\b)?(?:(?:INSERT|REPLACE)\s+(?:\w+\s+){0,2}INTO\b|DELETE\s+FROM\b|UPDATE\b(?:(?!\bSET\b).)+\bSET\b[^=?]*[=?])/isu;
/** Pruning old rows (`WHERE expires_at < ?`, `WHERE id NOT IN (SELECT … LIMIT ?)`), which may fail alone. */
const SWEEP = /^\s*DELETE\s+FROM\b.*?(?:<(?!>)|\bNOT\s+IN\s*\(\s*SELECT\b.*\bLIMIT\b)/isu;
/** An insert that keeps an existing row and then an update of the same table. */
const ENSURED_UPDATE = /^\s*INSERT\b(?=\s+(?:OR\s+)?IGNORE\b|.*\bDO\s+NOTHING\b).*?\bINTO\s+([\w.]+)(?![\w.]).*;\s*UPDATE\s+\1\s/isu;
/** Clearing a table and then filling it again. */
const REPLACED_ROWS = /^\s*DELETE\s+FROM\s+([\w.]+)(?![\w.]).*;\s*(?:INSERT|REPLACE)\s+(?:\w+\s+){0,2}INTO\s+\1(?![\w.])/isu;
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
  /** The statement that holds the `await`. */
  readonly statement: Node;
  /** What the result is stored in, or null when the statement itself does something with it. */
  readonly result: ReadonlySet<Place> | null;
}

/** A write of a run: a plain one, or the first one of a branch or loop. */
interface Step {
  readonly write: Write;
  /** All writes of the branch or loop, or the plain write. */
  readonly writes: readonly Write[];
  readonly statement: Node;
  readonly isPlain: boolean;
  readonly isReported: boolean;
}

export default defineRule({
  meta: {
    type: "problem",
    docs: { description: "Send SQL writes that belong together as one batch or transaction.", url: docsUrl(NAME) },
    schema: [],
    messages: {
      splitWrites: "Each of these SQL writes commits alone, so when one fails, half of the change stays. Send them together, also those of a branch or loop: `batch([...])` on D1, a transaction elsewhere.",
    },
  },
  createOnce(context) {
    /** The writes of every statement, also those in its branches and loops. */
    const writes = new Map<Node, Write[]>();
    /** For every database, whether a node holds a call or tag that manages a transaction. */
    const managed = new Map<string, Map<Node, boolean>>();
    return {
      before() {
        writes.clear();
        managed.clear();
        const path = { filename: context.filename, cwd: context.cwd };
        return !isTestFile(path, ["fixtureTree"]) && !SETUP_PATH.test(scopedFilename(path)) && !isGeneratedFile(path, context.sourceCode.text);
      },
      AwaitExpression(node) {
        for (const write of writesOf(node, context.sourceCode)) {
          for (const statement of statementsAround(write.statement)) {
            const known = writes.get(statement);
            if (known === undefined) writes.set(statement, [write]);
            else known.push(write);
          }
        }
      },
      "Program:exit"() {
        const reported = new Set<Write>();
        const lists = new Set([...writes.keys()].map((statement) => listOf(statement)));
        // Inner lists start later and go first, so that a run around them doesn't report them again.
        for (const list of [...lists].sort((one, other) => other.range[0] - one.range[0])) {
          for (const write of splitWrites(list, writes, reported, context.sourceCode)) {
            if (isInTransaction(list, write.handle, managed, context.sourceCode)) continue;
            reported.add(write);
            context.report({ node: write.node, messageId: "splitWrites" });
          }
        }
      },
    };
  },
});

function splitWrites(list: Node, writesIn: ReadonlyMap<Node, readonly Write[]>, reported: ReadonlySet<Write>, source: SourceCode): readonly Write[] {
  let run: Step[] = [];
  const runs = [run];
  const startRun = (): void => void runs.push(run = []);
  const isRepeated = isInLoop(list);
  for (const statement of statementsIn(list)) {
    const writes = writesIn.get(statement) ?? [];
    const isPlain = writes.every((write) => write.statement === statement);
    const isLooped = !isPlain && writes.some((write) => statementsAround(write.statement, statement).some(isLoop));
    const leaves = interrupts(statement, source, new Set(writes.flatMap((write) => [write.node, write.statement])));
    if (leaves || run.some(({ write: { result } }) => result === null || isUsedIn(statement, result))) startRun();
    // A loop often saves its progress, so that only the rows of a table that was just cleared belong to the write before it.
    const joins = isPlain || !leaves && !isRepeated && (!isLooped || replacesRows(run.at(-1)?.write, writes, source));
    for (const step of joins ? stepsOf(statement, writes, reported) : []) {
      if (!belongsTo(run, step.write, source)) startRun();
      run.push(step);
    }
    if (!isPlain && (!joins || isLooped || writes.some(({ result }) => result === null || result.size > 0))) startRun();
  }
  return runs.flatMap((steps) => secondOf(steps, source));
}

function stepsOf(statement: Node, writes: readonly Write[], reported: ReadonlySet<Write>): readonly Step[] {
  if (writes.every((write) => write.statement === statement)) return writes.map((write) => ({ write, writes: [write], statement, isPlain: true, isReported: false }));
  const isReported = writes.some((write) => reported.has(write));
  return writes.slice(0, 1).map((write) => ({ write, writes, statement, isPlain: false, isReported }));
}

function belongsTo(run: readonly Step[], write: Write, source: SourceCode): boolean {
  const first = run[0]?.write;
  return first === undefined || (source.getText(first.handle) === source.getText(write.handle) && !ENSURED_UPDATE.test(`${first.sql};${write.sql}`));
}

function secondOf(run: readonly Step[], source: SourceCode): readonly Write[] {
  const plain = run.filter(({ isPlain }) => isPlain)[1];
  if (plain !== undefined) return [plain.write];
  if (run.length < 2 || run.some(({ isReported }) => isReported)) return [];
  const facts = run.map(({ statement, writes }) => writes.map((write) => factsOf(write.statement, statement, source)));
  const second = run.find((_, index) => facts.slice(0, index).some((earlier) => canBothRun(earlier, facts[index] ?? [])));
  return second === undefined ? [] : [second.write];
}

function canBothRun(one: readonly ReturnType<typeof factsOf>[], other: readonly ReturnType<typeof factsOf>[]): boolean {
  return one.some((facts) => other.some((others) => !excludeEachOther(facts, others)));
}

function replacesRows(cleared: Write | undefined, writes: readonly Write[], source: SourceCode): boolean {
  return cleared !== undefined && writes.every(({ handle, sql }) =>
    source.getText(handle) === source.getText(cleared.handle) && REPLACED_ROWS.test(`${cleared.sql};${sql}`));
}

function isInLoop(list: Node): boolean {
  for (let node: Node | null = list; node !== null && !isFunction(node); node = parentOf(node)) if (isLoop(node)) return true;
  return false;
}

function interrupts(node: Node, source: SourceCode, own: ReadonlySet<Node>): boolean {
  switch (node.type) {
    case "AwaitExpression":
    case "ReturnStatement":
      if (!own.has(node)) return true;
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
  return !isFunction(node) && forEachAstChild(node, source.visitorKeys, (child) => interrupts(child, source, own));
}

function statementsAround(statement: Node, outer?: Node): readonly Node[] {
  const statements = [statement];
  for (let node = parentOf(statement); node !== null && statements.at(-1) !== outer; node = parentOf(node)) {
    if (node.type === "IfStatement" || node.type === "ForStatement" || node.type === "ForOfStatement") statements.push(node);
    else if (node.type !== "BlockStatement") break;
  }
  return statements;
}

function isUsedIn(statement: Node, result: ReadonlySet<Place>): boolean {
  return [...result].some((place) => typeof place === "string" || place.references.some(({ identifier }) =>
    identifier.range[0] >= statement.range[0] && identifier.range[1] <= statement.range[1]));
}

function writesOf(node: ESTree.AwaitExpression, source: SourceCode): readonly Write[] {
  const awaited = allOf(node.argument);
  const queries = awaited.map((value) => queryOf(value, source)).filter((query) => query !== null);
  // One write next to other work is no write of its own, so that it ends a run like any other `await`.
  const place = queries.length === 0 || queries.length === 1 && awaited.length > 1 ? null : placeOf(node, source);
  return place === null ? [] : queries.filter(({ handle }) => !isOpenTransaction(handle, place.statement, source)).map((query) => ({ node, ...query, ...place }));
}

function allOf(awaited: Node): readonly Node[] {
  const call = unwrapChain(awaited);
  if (call.type !== "CallExpression" || calleeName(call) !== "all") return [call];
  const receiver = receiverOf(call);
  const [list] = call.arguments;
  return receiver?.type === "Identifier" && receiver.name === "Promise" && list?.type === "ArrayExpression" ? list.elements.filter((element) => element !== null) : [call];
}

function queryOf(awaited: Node, source: SourceCode): Pick<Write, "handle" | "sql"> | null {
  const node = unwrapChain(awaited);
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

function writtenSql(node: Node | undefined, source: SourceCode): string | null {
  const sql = node === undefined ? "" : stripSqlNoise(queryText(node, source).replaceAll(QUOTED_NAME, "$2"));
  return WRITE.test(sql) && !SWEEP.test(sql) ? sql : null;
}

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

function isFromParameter(handle: Node, source: SourceCode): boolean {
  let root = unwrapChain(handle);
  while (root.type === "MemberExpression") root = unwrapChain(root.object);
  const choices = choicesOf(root);
  if (choices.length > 1) return choices.some((choice) => isFromParameter(choice, source));
  const definition = variableOf(root, source)?.defs[0];
  return definition?.type === "Parameter" || definition?.node.type === "VariableDeclarator" && definition.node.init !== null &&
    definition.node.init.range[1] < handle.range[0] && isFromParameter(definition.node.init, source);
}

function choicesOf(node: Node): readonly Node[] {
  const value = unwrapChain(node);
  if (value.type === "LogicalExpression") return [value.left, value.right].flatMap(choicesOf);
  return value.type === "ConditionalExpression" ? [value.consequent, value.alternate].flatMap(choicesOf) : [value];
}

function isOpenTransaction(handle: Node, statement: Node, source: SourceCode): boolean {
  const root = rootOf(handle);
  const init = initializerOf(root, source);
  const call = init.type === "AwaitExpression" ? unwrapChain(init.argument) : init;
  return [root, ...choicesOf(init)].some((value) => isTransaction(rootOf(value), statement, source)) || /\bTransactionSql\b/u.test(fieldTypeOf(root, source)) ||
    call.type === "CallExpression" && (opensTransaction(call) || call !== init && receiverOf(call) !== null && calleeName(call) === "connect");
}

function isInTransaction(list: Node, handle: Node, managed: Map<string, Map<Node, boolean>>, source: SourceCode): boolean {
  const database = source.getText(rootOf(handle));
  const known = managed.get(database) ?? new Map<Node, boolean>();
  managed.set(database, known);
  const holds = (node: Node): boolean => {
    const answer = known.get(node) ?? forEachAstChild(node, source.visitorKeys, manages);
    known.set(node, answer);
    return answer;
  };
  const manages = (node: Node): boolean => node.type === "TaggedTemplateExpression" && BEGIN.test(queryText(node, source)) ||
    node.type === "CallExpression" && managesTransaction(node, database, source) || !isFunction(node) && holds(node);
  for (let node: Node | null = list; node !== null; node = parentOf(node)) {
    const call = parentOf(node);
    if (holds(node) ||
      call?.type === "CallExpression" && (opensTransaction(call) || RUNS_IN_TRANSACTION.test(calleeName(call) ?? ""))) return true;
  }
  return false;
}

function managesTransaction(call: ESTree.CallExpression, database: string, source: SourceCode): boolean {
  const name = calleeName(call) ?? "";
  const [sql] = call.arguments;
  if (sql !== undefined && TAKES_BEGIN.test(name) && BEGIN.test(queryText(sql, source))) return true;
  const receiver = receiverOf(call);
  return receiver !== null && MANAGES_TRANSACTION.test(name) && source.getText(receiver) === database;
}

function rootOf(handle: Node): Node {
  const receiver = receiverOf(handle);
  return receiver === null ? handle : rootOf(receiver);
}

function listOf(statement: Node): Node {
  const parent = parentOf(statement);
  return parent?.type === "BlockStatement" || parent?.type === "Program" || parent?.type === "SwitchCase" ? parent : statement;
}

function statementsIn(list: Node): readonly Node[] {
  return list.type === "BlockStatement" || list.type === "Program" ? list.body : list.type === "SwitchCase" ? list.consequent : [list];
}
