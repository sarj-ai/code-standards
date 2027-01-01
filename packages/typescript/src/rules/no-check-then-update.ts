/**
 * @fileoverview no-check-then-update — report an SQL UPDATE whose allowed source state is checked in code but missing
 * from its WHERE.
 *
 * After `if (row.status !== "open") return;`, `UPDATE t SET status = 'taken' WHERE id = ?` lets two callers read the
 * same open row, both pass and both act. A condition in the WHERE is decided by the database, for one of them.
 */

import { defineRule, type ESTree, type Node, type SourceCode, type TsVariable, tsVariable } from "../types.js";
import { contains, forEachOwnAstChild, isFunction, parentOf, unconditionallyTerminates, unwrapChain } from "../utils/ast.js";
import { splitIdentifier } from "../utils/comments.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { createSqlListener, stripSqlNoise } from "../utils/sql.js";
import { enclosingFunction, stableConstInitializer, stableValueBinding } from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName } from "../utils/static-string.js";
import { awaitedCalls, reached } from "./_awaited-query.js";

const NAME = "no-check-then-update";
/** One whole UPDATE: its table, its assignments and its condition. */
const UPDATE = /^\s*UPDATE\s+([\w.]+)(?:\s+(?:AS\s+)?\w+)?\s+SET\s([^;]*?)\sWHERE\s([^;]*?)(?:\sRETURNING\s[^;]*)?;?\s*$/iu;
const ASSIGNED = /(?:^|,)\s*(\w+)\s*=\s*(?:(NULL|FALSE|0)\b|(\1\s*[+-]))?/giu;
/** `= ?`, `IN (...)`, and the forms that also match NULL: `IS ?` and `IS NOT DISTINCT FROM ?`. */
const EQUALS = String.raw`\s*(?:=|IN\b|IS\s+(?:NOT\s+DISTINCT\b|(?!(?:NOT|DISTINCT)\b)))`;
/** A version, a claim or the time of the last change in the WHERE already lets one caller through. */
const COMPARE_AND_SET = new RegExp(
  String.raw`version|revision|etag|claim|lease|(?<![bc])lock(?:ed)?_?(?:by|token|until)|(?:\battempt|content_?hash|(?:updated|modified)_?at)${EQUALS}`, "iu");
const CHANGE_TIME = /(?:updated|modified)_?at$/iu;
/** `${...}` that is not compared with anything is SQL that we cannot read. */
const UNKNOWN_CONDITION = /(?:^|\bAND|\?)\s*\?/iu;
/** A row lock, an advisory lock, a mutex or a strict isolation level; not `block`, `clock` or a `locked` column. */
const LOCKED = /for[\s_]*(?:no\s+key\s+)?update|(?<![bc])lock(?!ed)|blockConcurrency|mutex|exclusive|acquire_?lease|begin\s+immediate|behavior:\s*["']immediate|transaction\(\s*["']write|serializable|repeatable[\s_]*read/iu;
const INSERT_ONCE = /INSERT\s+OR\s+IGNORE|DO\s+NOTHING/iu;
const LOOP = /^(?:For|While|DoWhile)/u;

/** A row column that must have, or must lack, some value for the UPDATE to run. */
interface Check {
  readonly column: string;
  readonly row: Node;
  /** The expression that holds the column's value. */
  readonly value: Node;
  /** The condition that reads the column. */
  readonly test: Node;
  /** The SQL value that stops the UPDATE; `empty` or `filled` when having no value, or any value, stops it. */
  readonly rejects: string | null;
}

type Found = Omit<Check, "test">;
type Column = Omit<Found, "rejects">;

interface Update {
  readonly sql: string;
  readonly table: string;
  readonly assigned: readonly RegExpExecArray[];
  readonly assignments: string;
  readonly where: string;
}

interface ReadField {
  readonly name: string | null;
  readonly computed?: Node;
}

interface ReadPath {
  readonly root: Node | TsVariable;
  readonly fields: readonly ReadField[];
}

export default defineRule({
  meta: {
    type: "problem",
    docs: {
      description: "Put the state that a check requires into the WHERE of the UPDATE that follows it",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      checkThenUpdate:
        "`{{column}}` is checked in code, but this UPDATE changes it without repeating the condition in its WHERE, so two callers can both pass the check and both act. Repeat it there (`status = 'open'`, `status <> 'cancelled'`, `attempts < 5`) and go on only if a row changed. In a batch, put this UPDATE last and give the statements before it the same condition.",
    },
  },
  createOnce(context) {
    let reported = new Set<Node>();
    const listener = createSqlListener((_sql, text, original) => {
      const update = isFragment(text) ? null : parseUpdate(original);
      if (update === null || comparesAndSets(update) || UNKNOWN_CONDITION.test(update.where)) return;
      for (const use of usesOf(context.sourceCode, text)) checkUpdate(use, update);
    });
    const checkUpdate = (node: Node, update: Update): void => {
      const source = context.sourceCode;
      const owner = callingFunction(node);
      if (owner === null) return;
      const { gates, passed } = wayTo(node, owner);
      const checks = gates.flatMap(({ outcome, test }) => checksOf(source, test, outcome).map((check): Check => ({ ...check, test })));
      for (const [, column = "", empty, increment] of update.assigned) {
        // Named again: in the WHERE, or in a CASE that keeps the old state. `n = n + 1` keeps nothing.
        const names = `${update.assignments} ${update.where}`.match(new RegExp(`\\b${column}\\b`, "giu"))?.length;
        const same = checks.filter((candidate) => canonical(candidate.column) === canonical(column));
        const check = names !== (increment === undefined ? 1 : 2) ? undefined : same.find((candidate) =>
          (candidate.rejects !== "empty" || empty !== undefined) && readsTable(source, candidate, update, column));
        if (check === undefined || reported.has(check.row) || isProtected(source, owner, passed, update.table) ||
          repeats(update, column, same) && onlyEffect(source, node, same, literalOf(update, column) !== null)) continue;
        reported.add(check.row);
        context.report({ node, messageId: "checkThenUpdate", data: { column } });
        return;
      }
    };
    return {
      ...listener,
      before() {
        const source = context.sourceCode;
        const file = { filename: context.filename, cwd: context.cwd };
        listener.before();
        reported = new Set();
        return /\bUPDATE\b/iu.test(source.text) && !isTestFile(file) && !isGeneratedFile(file, source.text);
      },
    };
  },
});

function parseUpdate(sql: string): Update | null {
  const [, table, assignments = "", where = ""] = UPDATE.exec(stripSqlNoise(sql.replaceAll('"', ""))) ?? [];
  return table === undefined ? null : { sql, table, assignments, where, assigned: [...assignments.matchAll(ASSIGNED)] };
}

/** The WHERE asks for a version, or for the old value of a column that this UPDATE sets. */
function comparesAndSets({ assigned, where }: Update): boolean {
  return COMPARE_AND_SET.test(where) ||
    assigned.some(([, column]) => new RegExp(`\\b${column}${EQUALS}`, "iu").test(where));
}

/** `"UPDATE ..." + guard` and `${BASE} AND ...`: the whole condition is not in this text. */
function isFragment(text: Node): boolean {
  const parent = parentOf(text);
  return parent?.type === "TemplateLiteral" || parent?.type === "BinaryExpression" && parent.operator === "+";
}

/** The text itself, or each use of the constant that holds it, unless something is added to it. */
function usesOf(source: SourceCode, text: Node): Node[] {
  const holder = parentOf(text);
  if (holder?.type !== "VariableDeclarator") return [text];
  // A variable that is written again holds another text by then.
  return source.getDeclaredVariables(holder).map(tsVariable).filter((variable) => stableValueBinding(variable))
    .flatMap((variable) => variable.references.filter((reference) => reference.isRead()).map((reference) => reference.identifier as Node))
    .filter((use) => !isFragment(use));
}

/** Every check stops at the very value that this UPDATE sets, and it sets nothing else but the time of the change. */
function repeats(update: Update, column: string, checks: readonly Check[]): boolean {
  if (update.assigned.some(([, other = "", , increment]) => increment !== undefined || other !== column && !CHANGE_TIME.test(other))) return false;
  const constant = literalOf(update, column);
  return checks.every(({ rejects }) => rejects === "filled" || rejects === constant || rejects === "empty");
}

/** The constant that the UPDATE gives the column; null for `?` or `now()`, which differ from caller to caller. */
function literalOf({ sql }: Update, column: string): string | null {
  const [, value = null] = new RegExp(`\\b${column}"?\\s*=\\s*('[^']*'|\\d+|TRUE\\b|FALSE\\b|NULL\\b)`, "iu").exec(sql) ?? [];
  return value?.replace(/^TRUE$/iu, "1").replace(/^FALSE$/iu, "0") ?? null;
}

/** `owner` takes a lock, or the code passed before the UPDATE claims the row, itself or in a function of this file. */
function isProtected(source: SourceCode, owner: Node, passed: readonly Node[], table: string): boolean {
  const comments = source.getCommentsInside(owner);
  const starts = [owner.range[0], ...comments.map(({ range }) => range[1])];
  const code = starts.map((start, index) => source.text.slice(start, comments[index]?.range[0] ?? owner.range[1])).join("");
  return LOCKED.test(code) || passed.some((part) => reached(source, part).texts.some((text) => {
    const earlier = parseUpdate(text);
    // An insert claims the row only if its result is looked at.
    return LOCKED.test(text) || INSERT_ONCE.test(text) && part.type !== "ExpressionStatement" ||
      earlier !== null && earlier.table === table && comparesAndSets(earlier);
  }));
}

/** From the check on, nothing is done but this UPDATE, and callers get the same answer with and without it. */
function onlyEffect(source: SourceCode, update: Node, checks: readonly Check[], constant: boolean): boolean {
  const statement = droppedStatement(update);
  const tests = checks.map(({ test }) => test);
  const scope = tests[0] === undefined ? null : enclosingFunction(tests[0]);
  if (statement === null || scope?.body == null) return false;
  const start = Math.min(...tests.map((test) => test.range[0]));
  const answers = new Set(unconditionallyTerminates(scope.body) ? [] : [""]);
  const columns = checks.map(({ value }) => readPath(source, value, []));
  // The value that fills a column may have to be looked up first.
  const filled = checks.every(({ rejects }) => rejects === "filled");
  const acts = (node: Node): boolean => {
    if (node === statement || node.range[1] <= start || node.type === "CatchClause") return false;
    if (contains(node, statement)) return LOOP.test(node.type) && node.range[0] > start || forEachOwnAstChild(node, acts);
    const exits = node.range[0] > statement.range[1] || tests.some((test) => contains(parentOf(test) ?? test, node));
    if (node.type === "ReturnStatement" && exits) {
      if (columns.some((column) => tells(source, node, column))) return true;
      answers.add(node.argument === null ? "" : source.getText(node.argument));
    }
    if (node.type === "AwaitExpression") return !(filled && node.range[1] < statement.range[0] && parentOf(node)?.type === "VariableDeclarator");
    return node.type === "ExpressionStatement" || node.type === "ThrowStatement" && exits || !isFunction(node) && forEachOwnAstChild(node, acts);
  };
  // Two callers may fill a column with different values, and an answer would confirm both.
  return !acts(scope.body) && answers.size <= 1 && (constant || answers.has(""));
}

/** The value shows the checked column, the whole row or the list it came from, itself or through a variable, so it shows what the caller read. */
function tells(source: SourceCode, input: Node, checked: ReadPath, seen = new Set<Node>()): boolean {
  const node = unwrapChain(input);
  if (seen.has(node)) return false;
  seen.add(node);
  if (node.type === "Property" && !node.computed) return tells(source, node.value, checked, seen);
  // `rows.map(...)` shows `rows`; the name of a method is no field.
  if (node.type === "CallExpression" && indexOfAt(node) === null) {
    const callee = unwrapChain(node.callee);
    return [callee.type === "MemberExpression" ? callee.object : callee, ...node.arguments].some((part) => tells(source, part, checked, seen));
  }
  const shown = readPath(source, node, []);
  if (shown.root === checked.root) {
    // A shared prefix can expose the column. Sibling static fields cannot.
    return shown.fields.every(({ name }, index) => name === null || checked.fields[index]?.name == null || name === checked.fields[index]?.name) ||
      shown.fields.some(({ computed }) => computed !== undefined && tells(source, computed, checked, seen));
  }
  if (node.type === "Identifier") {
    const binding = findVariable(source.getScope(node), node.name);
    const initializer = binding === null ? null : earlierInitializer(binding, node);
    return initializer !== null && tells(source, initializer.value, checked, seen);
  }
  const namedMember = node.type === "MemberExpression" && !node.computed;
  return forEachOwnAstChild(node, (child) => tells(source, child, checked, seen), (key) => !namedMember || key !== "property");
}

/** Follow aliases and property accesses back to a binding or its initializer. */
function readPath(source: SourceCode, input: Node, fields: ReadField[]): ReadPath {
  const node = unwrapChain(input);
  if (node.type === "MemberExpression") {
    const name = getPropertyName(node);
    fields.unshift(name === null && node.computed ? { name, computed: node.property } : { name });
    return readPath(source, node.object, fields);
  }
  const index = indexOfAt(node);
  if (index !== null) return readPath(source, index.list, [index.field, ...fields]);
  if (node.type === "Identifier") {
    const binding = findVariable(source.getScope(node), node.name);
    const initializer = binding === null ? null : earlierInitializer(binding, node);
    const selected = initializer === null ? null : destructuredFields(initializer.pattern, initializer.name);
    if (initializer !== null && selected !== null) return readPath(source, initializer.value, [...selected, ...fields]);
    return { root: binding ?? node, fields };
  }
  return { root: node, fields };
}

function earlierInitializer(binding: TsVariable, use: Node) {
  const definition = binding.defs.length === 1 ? binding.defs[0] : undefined;
  if (definition?.type !== "Variable" || !stableValueBinding(binding)) return null;
  const { id, init } = definition.node as ESTree.VariableDeclarator;
  return init !== null && init.range[1] < use.range[0] ? { value: init, pattern: id, name: definition.name } : null;
}

/** `rows.at(0)` is `rows[0]`. */
function indexOfAt(node: Node): { readonly list: Node; readonly field: ReadField } | null {
  const callee = node.type === "CallExpression" ? unwrapChain(node.callee) : null;
  if (node.type !== "CallExpression" || callee?.type !== "MemberExpression" || getPropertyName(callee) !== "at") return null;
  const [index] = node.arguments;
  return index?.type === "Literal" ? { list: callee.object, field: { name: String(index.value) } } : null;
}

/** The fields that lead to a name in `const [{ used = false }] = rows`; null for a rest element. */
function destructuredFields(pattern: Node, name: Node): ReadField[] | null {
  const fields: ReadField[] = [];
  for (let child = name; child !== pattern;) {
    const parent = parentOf(child);
    if (parent?.type === "ArrayPattern") fields.unshift({ name: String(parent.elements.findIndex((element) => element === child)) });
    else if (parent?.type === "Property") {
      const field = getPropertyName(parent);
      fields.unshift(parent.computed ? { name: field, computed: parent.key } : { name: field });
    } else if (parent?.type !== "ObjectPattern" && parent?.type !== "AssignmentPattern") return null;
    child = parent;
  }
  return fields;
}

/** The statement that only runs the UPDATE: not a batch, not `log(await run(sql))`, nothing chained after it. */
function droppedStatement(update: Node): Node | null {
  let child = update;
  let parent = parentOf(update);
  while (parent?.type === "CallExpression" && (parent.callee === child || child === update || parent.arguments.length === 1) ||
    parent?.type === "TaggedTemplateExpression" ||
    parent?.type === "MemberExpression" && !/^(?:then|finally)$/u.test(getPropertyName(parent) ?? "")) {
    child = parent;
    parent = parentOf(child);
  }
  if (parent?.type === "AwaitExpression") parent = parentOf(parent);
  return parent?.type === "ExpressionStatement" ? parent : null;
}

function canonical(name: string): string {
  return splitIdentifier(name).join("_");
}

/** The function that holds `node`, or the one whose call runs it, as `db.transaction(async () => ...)` does. */
function callingFunction(node: Node): Node | null {
  const owner = enclosingFunction(node);
  return owner !== null && parentOf(owner)?.type === "CallExpression" ? callingFunction(owner) ?? parentOf(owner) : owner;
}

/** What runs before `node`: enclosing branches and earlier statements, but not the inside of branches that exit. */
function wayTo(node: Node, owner: Node) {
  const gates: { readonly outcome: boolean; readonly test: Node }[] = [];
  const passed: Node[] = [];
  const pass = (part: Node): void => {
    const exits = part.type === "IfStatement" && unconditionallyTerminates(part.consequent);
    if (exits) gates.push({ outcome: false, test: part.test });
    passed.push(exits ? part.test : part);
  };
  let child = node;
  for (let parent = parentOf(node); parent !== null && parent !== owner; child = parent, parent = parentOf(parent)) {
    if (parent.type === "SwitchStatement") continue;
    if (parent.type === "IfStatement") {
      if (parent.test !== child) gates.push({ outcome: parent.consequent === child, test: parent.test });
      passed.push(parent.test);
      continue;
    }
    const start = child.range[0];
    forEachOwnAstChild(parent, (part) => {
      if (part.range[1] <= start) pass(part);
    });
  }
  return { gates, passed };
}

/** Column checks that must succeed for `test` to come out as `outcome`. */
function checksOf(source: SourceCode, test: Node, outcome: boolean): Found[] {
  const node = unwrapChain(test);
  if (node.type === "UnaryExpression" && node.operator === "!") return checksOf(source, node.argument, !outcome);
  if (node.type === "LogicalExpression") {
    const left = checksOf(source, node.left, outcome);
    const right = checksOf(source, node.right, outcome);
    if ((node.operator === "&&") === outcome) return [...left, ...right];
    // Either side is enough, so only a column that both check is required; `row &&` is no condition of its own.
    const columns = new Set(left.map((check) => check.column));
    return right.filter((check) => columns.has(check.column) || source.getText(unwrapChain(node.left)) === source.getText(unwrapChain(check.row)));
  }
  if (node.type === "Identifier") {
    const alias = stableConstInitializer(source, node);
    if (alias !== null) return checksOf(source, alias.value, outcome);
  }
  const compared = node.type === "BinaryExpression" ? comparison(source, node, outcome) : null;
  if (compared !== null) return [compared];
  const direct = columnOf(source, node);
  return direct === null ? lookedUp(source, node) : [{ ...direct, rejects: outcome ? "empty" : "filled" }];
}

/** `row.status !== "open"`, with the constant on either side. */
function comparison(source: SourceCode, node: Extract<Node, { type: "BinaryExpression" }>, outcome: boolean): Found | null {
  if (!/^(?:[!=]==?|[<>]=?)$/u.test(node.operator)) return null;
  const [value, constant] = isConstant(node.right) ? [node.left, node.right] : [node.right, node.left];
  const check = columnOf(source, value);
  if (check === null || !isConstant(constant)) return null;
  const rejects = /^[<>]/u.test(node.operator) ? null : rejected(constant);
  if (node.operator.startsWith("=") !== outcome) return { ...check, rejects };
  return { ...check, rejects: rejects === "empty" ? "filled" : null };
}

/** A literal, `undefined`, `MAX_TRIES`, or a member of a constant such as `Status.Open`. */
function isConstant(node: Node): boolean {
  return node.type === "Literal" || node.type === "Identifier" && /^(?:undefined|[A-Z][A-Z\d_]*)$/u.test(node.name) ||
    node.type === "MemberExpression" && node.object.type === "Identifier" && /^[A-Z]/u.test(node.object.name);
}

/** The SQL text of a constant that a check rejects; null for one we cannot read, such as `Status.Open`. */
function rejected(constant: Node): string | null {
  if (constant.type !== "Literal") return constant.type === "Identifier" && constant.name === "undefined" ? "empty" : null;
  if (constant.value === null) return "empty";
  return typeof constant.value === "string" ? `'${constant.value}'` : String(Number(constant.value));
}

/** `DONE.includes(row.status)`, `DONE.has(row.status)` and `NEXT[row.status]`. */
function lookedUp(source: SourceCode, node: Node): Found[] {
  const found: Found[] = [];
  const visit = (current: Node): void => {
    const listed = current.type === "CallExpression" && /^(?:has|includes)$/u.test(getPropertyName(unwrapChain(current.callee)) ?? "");
    const key = listed ? current.arguments[0] : current.type === "MemberExpression" && current.computed ? current.property : undefined;
    const check = key === undefined ? null : columnOf(source, key);
    if (check !== null) found.push({ ...check, rejects: null });
    forEachOwnAstChild(current, visit);
  };
  visit(node);
  return found;
}

/** `row.status`, or a variable that holds it: `const { status } = row`, `const status = row.status`. */
function columnOf(source: SourceCode, input: Node): Column | null {
  const node = unwrapChain(input);
  if (node.type === "MemberExpression") {
    const column = getPropertyName(node);
    return column === null ? null : { column, row: node.object, value: node };
  }
  if (node.type !== "Identifier") return null;
  const definition = findVariable(source.getScope(node), node.name)?.defs[0];
  if (definition?.type !== "Variable") return null;
  const { init } = definition.node as ESTree.VariableDeclarator;
  if (init === null) return null;
  const holder = parentOf(definition.name);
  const property = holder?.type === "AssignmentPattern" ? parentOf(holder) : holder;
  if (property?.type === "Property") {
    const column = getPropertyName(property);
    return column === null ? null : { column, row: init, value: node };
  }
  return unwrapChain(init).type === "MemberExpression" ? columnOf(source, init) : null;
}

/** The value comes out of an `await` whose query, here or in a function of this file, takes the column from the table. */
function readsTable(source: SourceCode, check: Check, update: Update, column: string): boolean {
  return awaitedCalls(source, check.row).some((call) => {
    const { functions, texts } = reached(source, call);
    return texts.some((text) => takesColumn(text, update, column)) && !functions.some((body) => buildsColumn(source, body, check.column));
  });
}

/** The outer query selects the column from the table, and with a JOIN it names the column as the table's own. */
function takesColumn(sql: string, { table, where }: Update, column: string): boolean {
  let text = stripSqlNoise(sql.replaceAll('"', ""));
  // `(SELECT ...) AS status` is another table's value.
  for (let next = ""; next !== text;) [text, next] = [text.replaceAll(/\(\s*SELECT\b[^()]*\)(?:\s+AS\s+\w+)?|\([^()]*\)/giu, " "), text];
  const [, from, alias] = /\bFROM\s+([\w.]+)(?:\s+(?:AS\s+)?(\w+))?/iu.exec(text) ?? [];
  // A list that is joined from other texts may hold any column.
  const [, list = "*"] = /\bSELECT\s([^;]*?)\bFROM\b/iu.exec(text) ?? [];
  if (from?.toLowerCase() !== table.toLowerCase()) return false;
  // Read by `id` and written by another key: these are other rows, such as the children of the one that was read.
  if (/\bWHERE\s[^;]*\bid\s*=/iu.test(text) && !/\bid\b/iu.test(where)) return false;
  if (!/\bJOIN\b/iu.test(text)) return new RegExp(`[*?]|\\b${column}\\b`, "iu").test(list);
  return new RegExp(`\\b(?:${table}|${alias})\\.(?:\\*|${column}\\b)`, "iu").test(text);
}

/** An object in the function gives the column a value that is not the row's own, as in `{ status: "refused" }`. */
function buildsColumn(source: SourceCode, node: Node, column: string): boolean {
  return node.type === "Property" && getPropertyName(node) === column && !source.getText(node.value).includes(column) ||
    forEachOwnAstChild(node, (child) => buildsColumn(source, child, column));
}
