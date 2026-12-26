/**
 * @fileoverview no-query-error-before-data — report an early exit on a bare `isError` of a TanStack Query result
 * that the function goes on to read `data` from.
 *
 * A failed background refetch sets `isError` and keeps `data`, so the exit replaces loaded content with the error.
 */

import { defineRule, type Node, type SourceCode } from "../types.js";
import { parentOf, unconditionallyTerminates, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { enclosingFunction } from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName } from "../utils/static-string.js";

const NAME = "no-query-error-before-data";
const QUERY_PACKAGE = /^@tanstack\/[a-z-]*query/u;
// A mutation never refetches, and `useQueries` and `useSuspenseQueries` return an array or whatever its `combine` makes.
const QUERY_HOOK = /^use(?!.*(?:Queries|Mutation)$)[A-Z]/u;

export default defineRule({
  meta: {
    type: "problem",
    docs: {
      description: "Keep loaded TanStack Query data when a background refetch fails: exit on `isLoadingError`, not on a bare `isError`.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      noQueryErrorBeforeData:
        "`isError` is also true after a failed refetch, while `data` still holds the last result, so this exit replaces loaded content with the error. Exit on `isLoadingError`, or on `isError` together with `data === undefined` or the kind of error, and report a failed refetch beside the content.",
    },
  },
  createOnce(context) {
    return {
      before() {
        const source = context.sourceCode;
        const file = { filename: context.filename, cwd: context.cwd };
        return source.text.includes("isError") && !isTestFile(file) && !isGeneratedFile(file, source.text) &&
          source.ast.body.some((statement) =>
            statement.type === "ImportDeclaration" && QUERY_PACKAGE.test(String(statement.source.value)));
      },
      IfStatement(node: Node) {
        if (node.type !== "IfStatement" || !unconditionallyTerminates(node.consequent)) return;
        const owner = enclosingFunction(node);
        const block = parentOf(node);
        if (owner === null || block?.type !== "BlockStatement" || block !== owner.body) return;
        const source = context.sourceCode;
        const result = flagOwner(source, node.test, "isError");
        // An exit on `isFetching` hides the content on every fetch anyway: the feature wants fresh data or none.
        if (result === null || !isQueryResult(source, result) || block.body.some((exit) =>
          exit.type === "IfStatement" && unconditionallyTerminates(exit.consequent) &&
          alternatives(exit.test).some((test) => flagOwner(source, test, "isFetching") === result))) return;
        const [, end] = owner.range;
        if (dataReads(source, result).some((read) => read.range[0] > node.range[1] && read.range[1] <= end)) {
          context.report({ node: node.test, messageId: "noQueryErrorBeforeData" });
        }
      },
    };
  },
});

/** The operands of `a || b || c`, or the test itself. */
function alternatives(test: Node): Node[] {
  const read = unwrapExpression(test);
  return read.type === "LogicalExpression" && read.operator === "||"
    ? [...alternatives(read.left), ...alternatives(read.right)] : [read];
}

/**
 * The declaration `test` takes `flag` from, when `test` is nothing but that flag: the name of the result in
 * `result.isError`, or the pattern in `const { isError } = result`.
 */
function flagOwner(source: SourceCode, test: Node, flag: string): Node | null {
  const read = unwrapExpression(test);
  if (read.type === "MemberExpression") {
    const result = unwrapExpression(read.object);
    if (getPropertyName(read) !== flag || result.type !== "Identifier") return null;
    return findVariable(source.getScope(read), result.name)?.identifiers[0] ?? null;
  }
  if (read.type !== "Identifier") return null;
  const [name] = findVariable(source.getScope(read), read.name)?.identifiers ?? [];
  const property = name === undefined ? null : parentOf(name);
  const pattern = property === null ? null : parentOf(property);
  return property?.type === "Property" && getPropertyName(property) === flag && pattern?.type === "ObjectPattern"
    ? pattern : null;
}

/** Every read of `data` of the result that `owner` declares. */
function dataReads(source: SourceCode, owner: Node): Node[] {
  if (owner.type === "Identifier") {
    return (findVariable(source.getScope(owner), owner.name)?.references ?? []).flatMap((reference) => {
      const member = parentOf(reference.identifier);
      return member?.type === "MemberExpression" && member.object === reference.identifier &&
        getPropertyName(member) === "data" ? [member] : [];
    });
  }
  if (owner.type !== "ObjectPattern") return [];
  return owner.properties.flatMap((sibling) => {
    if (sibling.type !== "Property" || getPropertyName(sibling) !== "data") return [];
    const bound = sibling.value.type === "AssignmentPattern" ? sibling.value.left : sibling.value;
    if (bound.type !== "Identifier") return [];
    return (findVariable(source.getScope(bound), bound.name)?.references ?? [])
      .map((reference) => reference.identifier as Node).filter((read) => read !== bound);
  });
}

/**
 * Whether `declaration` holds the result of a hook call, or a parameter typed as a query result. Awaited
 * responses and plain `isError` props are not queries.
 */
function isQueryResult(source: SourceCode, declaration: Node): boolean {
  const declarator = parentOf(declaration);
  if (declarator?.type === "VariableDeclarator") {
    const init = declarator.init === null ? null : unwrapExpression(declarator.init);
    if (init?.type !== "CallExpression") return false;
    const callee: Node = unwrapExpression(init.callee);
    const name = callee.type === "Identifier" ? callee.name : callee.type === "MemberExpression" ? getPropertyName(callee) : null;
    return name !== null && QUERY_HOOK.test(name);
  }
  const owner = enclosingFunction(declaration);
  return declaration.type === "Identifier" && owner !== null && owner.params.some((parameter: Node) =>
    parameter.range[0] <= declaration.range[0] && declaration.range[1] <= parameter.range[1] &&
    new RegExp(`(?<![\\w$])${declaration.name.replaceAll("$", String.raw`\$`)}\\??:\\s*Use\\w*QueryResult\\b`, "u").test(source.getText(parameter)));
}
