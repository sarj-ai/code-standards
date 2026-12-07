/** @fileoverview timestamp-order-requires-tiebreaker — Require stable ordering for bounded SQL queries sorted by time. */

import { defineRule } from "../types.js";
import { unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { stripSqlNoise } from "../utils/sql.js";
import { getPropertyName, staticString } from "../utils/static-string.js";

const NAME = "timestamp-order-requires-tiebreaker";
const SQL_TOKEN = /[A-Za-z_][\w$]*|\d+|\S/gu;
const UNSUPPORTED_QUOTING = /[\x60[\]\\]/u;
const ORDERED_SELECT = /^\s*(?:WITH\b.*?)?SELECT (?<projection>.+?) FROM .+? ORDER BY (?<order>.+?) (?<bound>LIMIT|OFFSET|FETCH)\b(?<tail>.*)$/iu;
const GROUPED_OR_COMPOUND = /\b(?:SELECT DISTINCT|GROUP BY|HAVING|UNION|INTERSECT|EXCEPT|WINDOW)\b/iu;
const AGGREGATE_PROJECTION = /^(?:AVG|COUNT|GROUP_CONCAT|MAX|MIN|SUM|TOTAL) \( \)(?: AS \w+)?$/iu;
const TIMESTAMP = /^(?:[a-z_][\w$]* \. )*[a-z_][\w$]*_at(?: (?:ASC|DESC))?(?: NULLS (?:FIRST|LAST))?$/iu;
const PSEUDO_KEY = /^(?:(?:RANDOM|RAND|NEWID|UUID|NOW|CLOCK_TIMESTAMP) \( \)|NULL)(?: (?:ASC|DESC))?$/iu;
const ORDER_SUFFIX = /(?: (?:ASC|DESC))?(?: NULLS (?:FIRST|LAST))?$/iu;
const PROJECTION_ALIAS = / AS [a-z_][\w$]*$/iu;

function unstableOrdering(tokens: readonly string[]): boolean {
  const parents: string[][] = [];
  let scope: string[] = [];
  let found = false;
  for (const [index, token] of tokens.entries()) {
    if (token === ";" && index !== tokens.length - 1) return false;
    if (token === ")") {
      const parent = parents.pop();
      if (parent === undefined) return false;
      found = needsTiebreaker(scope) || found;
      scope = parent;
    }
    scope.push(token);
    if (token === "(") {
      parents.push(scope);
      scope = [];
    }
  }
  return parents.length === 0 && (found || needsTiebreaker(scope));
}

function needsTiebreaker(scope: readonly string[]): boolean {
  const query = scope.join(" ");
  if (GROUPED_OR_COMPOUND.test(query)) return false;
  const match = ORDERED_SELECT.exec(query);
  const projection = match?.groups?.["projection"];
  const order = match?.groups?.["order"];
  const bound = match?.groups?.["bound"]?.toUpperCase();
  const tail = match?.groups?.["tail"];
  if (projection === undefined || order === undefined || tail === undefined || AGGREGATE_PROJECTION.test(projection) ||
    bound === "FETCH" && /\bWITH TIES\b/iu.test(tail) || bound === "LIMIT" && /^ - 1(?: ;)?$/u.test(tail)) return false;
  const lastDeterministic = order.split(" , ").findLast(item => !PSEUDO_KEY.test(item));
  return lastDeterministic !== undefined && TIMESTAMP.test(lastDeterministic) &&
    projection.replace(PROJECTION_ALIAS, "").toUpperCase() !== lastDeterministic.replace(ORDER_SUFFIX, "").toUpperCase();
}

export default defineRule({
  meta: {
    type: "problem",
    docs: { description: "Add a deterministic tiebreaker to bounded timestamp-ordered SQL reads.", url: docsUrl(NAME) },
    schema: [],
    messages: { unstable: "Add a stable unique key after the timestamp order. For keyset pagination, use the same ordering tuple in the cursor predicate." },
  },
  createOnce(context) {
    return {
      before() {
        const file = { filename: context.filename, cwd: context.cwd };
        return !isTestFile(file) && !isGeneratedFile(file, context.sourceCode.text);
      },
      CallExpression(node) {
        const callee = unwrapExpression(node.callee);
        if (callee.type !== "MemberExpression" || getPropertyName(callee) !== "prepare" || node.arguments.length !== 1) return;
        const query = staticString(node.arguments[0]);
        if (query === null || !/_at\b/iu.test(query) || UNSUPPORTED_QUOTING.test(query)) return;
        const sql = stripSqlNoise(query, { preserveQuotedTokens: true });
        const tokens = sql.match(SQL_TOKEN) ?? [];
        if (unstableOrdering(tokens)) context.report({ node, messageId: "unstable" });
      },
    };
  },
});
