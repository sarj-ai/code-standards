/**
 * @fileoverview no-query-write-over-running-fetch — report a TanStack Query cache write that leaves a running fetch
 * of the same query alone.
 *
 * `setQueryData` does not stop a fetch. One that started before a save can finish after the write and put the old
 * answer back.
 */

import { defineRule, type Node, type SourceCode } from "../types.js";
import { forEachOwnAstChild, parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { stableConstInitializer } from "../utils/stable-value-binding.js";
import { getPropertyName } from "../utils/static-string.js";

const NAME = "no-query-write-over-running-fetch";
const QUERY_PACKAGE = /^@tanstack\/[a-z-]*query/u;
const SETTLES_FETCH: ReadonlySet<string> = new Set([
  "cancelQueries", "invalidateQueries", "isFetching", "refetchQueries", "resetQueries",
]);
/** A file whose cached values are not refetched on their own: client state kept in the query cache. */
const NEVER_REFETCHES = /\bskipToken\b|\bstaleTime:\s*(?:Infinity|"static")|\benabled:\s*false\b/u;

export default defineRule({
  meta: {
    type: "problem",
    docs: {
      description: "Cancel or restart a running fetch when `setQueryData` writes the answer of a save.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      noQueryWriteOverRunningFetch:
        "`setQueryData` does not stop a fetch that is already running: one that started before the save can finish after this write and put the old answer back. Call `cancelQueries` for the key before the write, or `invalidateQueries` after it.",
    },
  },
  createOnce(context) {
    return {
      before() {
        const source = context.sourceCode;
        const file = { filename: context.filename, cwd: context.cwd };
        return source.text.includes("setQueryData") && !NEVER_REFETCHES.test(source.text) &&
          !isTestFile(file) && !isGeneratedFile(file, source.text) &&
          source.ast.body.some((statement) =>
            statement.type === "ImportDeclaration" && QUERY_PACKAGE.test(String(statement.source.value)));
      },
      CallExpression(node: Node) {
        if (node.type !== "CallExpression") return;
        const callee = unwrapExpression(node.callee);
        if (callee.type !== "MemberExpression" || getPropertyName(callee) !== "setQueryData" || isNewClient(context.sourceCode, callee.object) || isSettled(node)) return;
        context.report({ node: callee.property, messageId: "noQueryWriteOverRunningFetch" });
      },
    };
  },
});

/** A client made in this file for one request or test has nothing running yet. */
function isNewClient(source: SourceCode, receiver: Node): boolean {
  const client = unwrapExpression(receiver);
  return client.type === "Identifier" && stableConstInitializer(source, client)?.value.type === "NewExpression";
}

/** Whether a statement that runs together with `write` cancels, restarts or checks for a fetch. */
function isSettled(write: Node): boolean {
  let child = write;
  for (let node = parentOf(write); node !== null; child = node, node = parentOf(node)) {
    if ((node.type === "BlockStatement" && node.body.some((statement) => callsSettle(statement, false))) || (node.type === "TryStatement" && node.finalizer !== null && node.finalizer !== child &&
      node.finalizer.body.some((statement) => callsSettle(statement, false)))) return true;
    if (node.type === "Property" && node.value === child) {
      // A list read that also fills the entries it contains writes answers as fresh as any running fetch.
      if (getPropertyName(node) === "queryFn") return true;
      const options = parentOf(node);
      if (options?.type === "ObjectExpression" && options.properties.some((sibling) =>
        sibling.type === "Property" && sibling !== node &&
        ["onMutate", "onSettled"].includes(getPropertyName(sibling) ?? "") && callsSettle(sibling.value, true))) return true;
    }
  }
  return false;
}

/** Whether `node` calls a client method that settles a fetch; without `deep`, only outside nested blocks and functions. */
function callsSettle(node: Node, deep: boolean): boolean {
  if (node.type === "CallExpression") {
    const callee = unwrapExpression(node.callee);
    if (callee.type === "MemberExpression" && SETTLES_FETCH.has(getPropertyName(callee) ?? "")) return true;
  }
  let found = false;
  forEachOwnAstChild(node, (child) => {
    if (found || (!deep && (child.type === "BlockStatement" || child.type.includes("Function")))) return;
    found = callsSettle(child, deep);
  });
  return found;
}
