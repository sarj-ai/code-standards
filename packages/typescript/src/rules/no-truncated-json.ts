/** @fileoverview no-truncated-json — JSON text cut to a length before an SQL write no longer parses when it is read. */

import { defineRule, type ESTree, type Node, type SourceCode } from "../types.js";
import { isFunction, outerExpression, parentOf } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isPresent } from "../utils/is-present.js";
import { createLogMatcher } from "../utils/logging.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { queryText, receiverOf } from "../utils/sql-query.js";
import { calleeName } from "../utils/sql-transaction.js";
import { sqlTextOf, stripSqlNoise } from "../utils/sql.js";
import { behindConstants, stableFunction } from "../utils/stable-value-binding.js";
import { getPropertyName, isUnshadowedGlobal, shortCircuits, staticValue } from "../utils/static-string.js";
import { contains } from "./_settling-helper.js";

const NAME = "no-truncated-json";
const CUTS: ReadonlySet<string | null> = new Set(["slice", "substr", "substring"]);
/** Require SQL write clauses so English prose ("Update the set of...") does not match. */
const WRITE = /(?:^|[;)])\s*(?:INSERT\s+(?:OR\s+\w+\s+)?INTO\s+[\w."`[\]]+[^;]*\b(?:DEFAULT\s+VALUES|SELECT|VALUES)\b|REPLACE\s+INTO\s+[\w."`[\]]+[^;]*\b(?:SELECT|VALUES)\b|MERGE\s+INTO\b[^;]*\b(?:USING|WHEN)\b|UPDATE\s+[\w."`[\]]+\s+SET\s+[\w."`[\]]+\s*=)/iu;
const NO_WRITE = /^\s*(?:\(*\s*SELECT|DELETE|DESCRIBE|EXPLAIN|PRAGMA|SHOW|WITH)\b/iu;
const STATEMENT_CALL = /^(?:bind|exec|execute|run|values)$/u;
const READ_CHAIN = /^(?:all|first|get|pluck|raw)$/u;
const NON_WRITE_CALL = /^(?:capture(?:Exception|Message)|catch|finally|report(?:Error|Exception|Message)?|return|sendEvent|then)$/u;
const SQL_TAG = /(?:^|\$)(?:sql|executeRaw|queryRaw)$/iu;
const LOGS = createLogMatcher();

const JSON_TEXT = new WeakMap<Node, boolean>();

function origins(value: Node, source: SourceCode): readonly Node[] {
  // The values that are not fixed, one step behind a choice or the call of a local function with one such result.
  const isOpen = (node: Node): boolean => staticValue(behindConstants(node, source)) === null;
  if (value.type === "ConditionalExpression") return conditionalOrigins(value, source).filter(isOpen);
  if (value.type === "LogicalExpression") {
    const left = staticValue(behindConstants(value.left, source));
    if (left !== null) return shortCircuits(value.operator, left.value) ? [] : [value.right].filter(isOpen);
    return (value.operator === "&&" ? [value.right] : [value.left, value.right]).filter(isOpen);
  }
  if (value.type === "CallExpression") return [stableFunction(source, value.callee)].filter(isPresent);
  if (!isFunction(value) || value.body === null) return [];
  const results = value.body.type === "BlockStatement" ? returnedValues(value.body).filter(isOpen) : [value.body];
  return results.length === 1 ? results : [];
}

function conditionalOrigins(value: ESTree.ConditionalExpression, source: SourceCode): readonly Node[] {
  const test = staticValue(behindConstants(value.test, source));
  if (test !== null) return [test.value ? value.consequent : value.alternate];
  const branches: Node[] = [];
  if (!isLengthGuardedCut(value.test, value.consequent, true, source)) branches.push(value.consequent);
  if (!isLengthGuardedCut(value.test, value.alternate, false, source)) branches.push(value.alternate);
  return branches;
}

function isLengthGuardedCut(testNode: Node, branchNode: Node, whenTrue: boolean, source: SourceCode): boolean {
  const test = behindConstants(testNode, source);
  const branch = behindConstants(branchNode, source);
  if (test.type !== "BinaryExpression" || branch.type !== "CallExpression" || !CUTS.has(calleeName(branch))) return false;
  const receiver = receiverOf(branch);
  const [rawStart, rawEnd] = branch.arguments;
  if (receiver === null || rawStart === undefined || rawEnd === undefined || staticValue(behindConstants(rawStart, source))?.value !== 0) return false;
  const target = behindConstants(receiver, source);
  const lengthOn = (node: Node): boolean => node.type === "MemberExpression" && getPropertyName(node) === "length" && behindConstants(node.object, source) === target;
  const op = test.operator;
  const guardedLeft = lengthOn(test.left) && (whenTrue ? op === "<=" || op === "<" : op === ">" || op === ">=");
  const guardedRight = lengthOn(test.right) && (whenTrue ? op === ">=" || op === ">" : op === "<" || op === "<=");
  if (!guardedLeft && !guardedRight) return false;
  const bound = behindConstants(guardedLeft ? test.right : test.left, source);
  const end = behindConstants(rawEnd, source);
  const boundVal = staticValue(bound)?.value;
  const endVal = staticValue(end)?.value;
  return bound === end ||
    (bound.type === "Identifier" && end.type === "Identifier" && bound.name === end.name) ||
    (typeof boundVal === "number" && typeof endVal === "number" && boundVal <= endVal);
}

function returnedValues(body: Node): readonly Node[] {
  const values: Node[] = [];
  contains(body, (node) => {
    if (node.type === "ReturnStatement" && node.argument !== null) values.push(node.argument);
    return false;
  });
  return values;
}

function isJsonText(node: Node, source: SourceCode): boolean {
  // Whole or cut JSON text. In a choice, every value that is not fixed must be such a text.
  const value = behindConstants(node, source);
  const known = JSON_TEXT.get(value);
  if (known !== undefined) return known;
  // A function that calls itself ends here.
  JSON_TEXT.set(value, false);
  const next = origins(value, source);
  const isJson = isStringify(value, source) || isCutJson(value, source) || (next.length > 0 && next.every((origin) => isJsonText(origin, source)));
  JSON_TEXT.set(value, isJson);
  return isJson;
}

function isStringify(value: Node, source: SourceCode): boolean {
  const receiver = receiverOf(value);
  return value.type === "CallExpression" && calleeName(value) === "stringify" &&
    receiver?.type === "Identifier" && receiver.name === "JSON" && isUnshadowedGlobal(source, receiver);
}

function isCutJson(value: Node, source: SourceCode): boolean {
  const receiver = receiverOf(value);
  if (receiver === null || value.type !== "CallExpression" || !CUTS.has(calleeName(value))) return false;
  const [rawStart, rawEnd] = value.arguments;
  if (rawStart === undefined || rawEnd === undefined) return false;
  const start = behindConstants(rawStart, source);
  const end = behindConstants(rawEnd, source);
  if (staticValue(start)?.value !== 0 || isNonTruncatingEnd(end, receiver, source)) return false;
  return isJsonText(receiver, source);
}

function isNonTruncatingEnd(end: Node, receiver: Node, source: SourceCode): boolean {
  if ((end.type === "Identifier" && (end.name === "undefined" || end.name === "Infinity")) ||
    (end.type === "MemberExpression" && getPropertyName(end) === "length" && behindConstants(end.object, source) === behindConstants(receiver, source))) {
    return true;
  }
  const endStatic = staticValue(end);
  if (endStatic === null) return false;
  const limit = endStatic.value;
  return limit === undefined || limit === Infinity || Number.isNaN(Number(limit)) || Number(limit) < 0;
}

function isWrite(text: string): boolean {
  return WRITE.test(stripSqlNoise(text));
}

function isSqlTag(tag: Node): boolean {
  const name = tag.type === "Identifier" ? tag.name : tag.type === "MemberExpression" ? getPropertyName(tag) : null;
  return name !== null && SQL_TAG.test(name);
}

function writesArguments(call: ESTree.CallExpression, source: SourceCode): boolean {
  // Whether the arguments go into a row, as in `db.prepare(sql).bind(value)` and `db.run(sql, value)`.
  const name = calleeName(call) ?? "";
  if (LOGS.isLoggingCall(call) || NON_WRITE_CALL.test(name)) return false;
  if (call.arguments.some((argument) => isWrite(queryText(argument, source)))) return true;
  const receiver = receiverOf(call);
  if (receiver === null || !STATEMENT_CALL.test(name)) return false;
  const statement = behindConstants(receiver, source);
  if (statement.type !== "CallExpression") return false;
  const query = queryText(statement.arguments[0] ?? statement, source);
  return isWrite(query) ||
    (calleeName(statement) === "prepare" && receiverOf(statement) !== null && !NO_WRITE.test(stripSqlNoise(query)) && !isReadChained(call));
}

function isReadChained(call: ESTree.CallExpression): boolean {
  const outer = outerExpression(call);
  const member = parentOf(outer);
  if (member?.type !== "MemberExpression" || member.object !== outer) return false;
  const parentCall = parentOf(outerExpression(member));
  return parentCall?.type === "CallExpression" && READ_CHAIN.test(getPropertyName(member) ?? "");
}

export default defineRule({
  meta: {
    type: "problem",
    docs: { description: "Do not cut `JSON.stringify` text to a length before you store it.", url: docsUrl(NAME) },
    schema: [],
    messages: {
      cutJson:
        "A value longer than this limit is stored as text that no longer parses: the write succeeds, and the reader throws or loses the record later. Shorten the long fields before `JSON.stringify`, or store valid JSON that says it was cut: `json.length > MAX ? JSON.stringify({ truncated: true, preview: json.slice(0, MAX) }) : json`.",
    },
  },
  createOnce(context) {
    let followed = new Set<Node>();
    const check = (parameters: readonly Node[]): void => {
      // A callback, as in `db.run(sql).then(callback)`, is no parameter.
      const pending = parameters.filter((parameter) => !isFunction(behindConstants(parameter, context.sourceCode)));
      for (const node of pending) {
        const value = behindConstants(node, context.sourceCode);
        if (followed.has(value)) continue;
        followed.add(value);
        if (isCutJson(value, context.sourceCode)) context.report({ node: value, messageId: "cutJson" });
        else if (value.type === "ArrayExpression") pending.push(...value.elements.filter((element) => element !== null));
        else if (value.type === "SpreadElement") pending.push(value.argument);
        else if (isJsonText(value, context.sourceCode)) pending.push(...origins(value, context.sourceCode));
      }
    };
    return {
      before() {
        followed = new Set();
        const file = { filename: context.filename, cwd: context.cwd };
        return context.sourceCode.text.includes("stringify") && !isTestFile(file) && !isGeneratedFile(file, context.sourceCode.text);
      },
      CallExpression(node) {
        if (writesArguments(node, context.sourceCode)) check(node.arguments);
      },
      TaggedTemplateExpression(node) {
        if (isSqlTag(node.tag) && isWrite(sqlTextOf(node) ?? "")) check(node.quasi.expressions);
      },
    };
  },
});
