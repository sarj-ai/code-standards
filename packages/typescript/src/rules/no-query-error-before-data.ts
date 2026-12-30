/**
 * @fileoverview no-query-error-before-data — report an early exit, or a JSX branch, on a bare `isError` of a
 * TanStack Query result whose `data` the other path shows.
 *
 * A failed background refetch sets `isError` and keeps `data`, so the error replaces loaded content.
 */

import { defineRule, type ESTree, type Node, type SourceCode } from "../types.js";
import { outerExpression, parentOf, unconditionallyTerminates, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { enclosingFunction, isConstDeclaration } from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName } from "../utils/static-string.js";

const NAME = "no-query-error-before-data";
const QUERY_PACKAGE = /^@tanstack\/[a-z-]*query/u;
const JSX_VIEW: ReadonlySet<string> = new Set(["JSXElement", "JSXFragment"]);
// A mutation never refetches, and `useQueries` and `useSuspenseQueries` return an array or whatever its `combine` makes.
const QUERY_HOOK = /^use(?!.*(?:Queries|Mutation)$)[A-Z]/u;

export default defineRule({
  meta: {
    type: "problem",
    docs: {
      description: "Keep loaded TanStack Query data when a background refetch fails: test `isLoadingError`, not a bare `isError`.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      noQueryErrorBeforeData:
        "`isError` is also true after a failed refetch, while `data` still holds the last result, so this branch replaces loaded content with the error. Test `isLoadingError`, or `isError` together with `data === undefined` or with the kind of error, and report a failed refetch beside the content.",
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
        if (result === null || !isQueryResult(source, result) || exitsOnFetching(source, block, result)) return;
        const [, end] = owner.range;
        if (dataReads(source, result).some((read) => read.range[0] > node.range[1] && read.range[1] <= end)) {
          context.report({ node: node.test, messageId: "noQueryErrorBeforeData" });
        }
      },
      ConditionalExpression(node: Node) {
        if (node.type !== "ConditionalExpression" || !JSX_VIEW.has(unwrapExpression(node.consequent).type)) return;
        const source = context.sourceCode;
        const result = flagOwner(source, node.test, "isError");
        if (result === null || !isQueryResult(source, result)) return;
        const body = enclosingFunction(node)?.body;
        if ((body?.type === "BlockStatement" && exitsOnFetching(source, body, result)) || followsFetchingBranch(source, node, result)) return;
        const [start, end] = node.alternate.range;
        if (shownReads(source, result).some((read) => read.range[0] >= start && read.range[1] <= end)) {
          context.report({ node: node.test, messageId: "noQueryErrorBeforeData" });
        }
      },
    };
  },
});

/** Whether `test` holds on every fetch of `result`: the feature then wants fresh data or none. */
function testsFetching(source: SourceCode, test: Node, result: Node): boolean {
  return alternatives(test).some((part) => flagOwner(source, part, "isFetching") === result);
}

function exitsOnFetching(source: SourceCode, block: ESTree.BlockStatement, result: Node): boolean {
  return block.body.some((exit) => exit.type === "IfStatement" && unconditionallyTerminates(exit.consequent) &&
    testsFetching(source, exit.test, result));
}

/** Whether `node` is the "else" of a conditional expression that hides the content on every fetch. */
function followsFetchingBranch(source: SourceCode, node: Node, result: Node): boolean {
  const branch = outerExpression(node);
  const parent = parentOf(branch);
  return parent?.type === "ConditionalExpression" && parent.alternate === branch &&
    (testsFetching(source, parent.test, result) || followsFetchingBranch(source, parent, result));
}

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

/** Every read of `data`, and of a constant computed from it in the same function (`const notes = query.data ?? []`). */
function shownReads(source: SourceCode, owner: Node): Node[] {
  const reads = new Set(dataReads(source, owner));
  for (const read of reads) {
    const declaration = declaratorAround(read);
    if (declaration?.id.type !== "Identifier") continue;
    const { id } = declaration;
    // A `Set` also visits what is added while it is walked, so constants made from constants are followed.
    for (const { identifier } of findVariable(source.getScope(id), id.name)?.references ?? []) {
      if (identifier !== id) reads.add(identifier);
    }
  }
  return [...reads];
}

/** The `const` whose initializer evaluates `read`, or null when a statement or another function comes first. */
function declaratorAround(read: Node): ESTree.VariableDeclarator | null {
  let node: Node | null = read;
  while (node !== null && node.type !== "VariableDeclarator") {
    if (node.type.endsWith("Statement") || node.type.includes("Function")) return null;
    node = parentOf(node);
  }
  return node !== null && isConstDeclaration(parentOf(node)) ? node : null;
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
