/** @fileoverview no-async-reduce — report `reduce` calls that chain promises where a loop with `await` says the same. */

import { defineRule, type ESTree, type Node, type SourceCode } from "../types.js";
import { outerExpression, parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile } from "../utils/paths.js";
import { stableConstInitializer, stableFunctionDeclaration } from "../utils/stable-value-binding.js";
import { getPropertyName } from "../utils/static-string.js";

const NAME = "no-async-reduce";
const SUMMARY = "Write an async reduce as a loop with await.";

const CHAIN_METHODS: ReadonlySet<string> = new Set(["finally", "then"]);

type Callback = ESTree.ArrowFunctionExpression | ESTree.Function;

export default defineRule({
  meta: {
    type: "suggestion",
    docs: { description: SUMMARY, url: docsUrl(NAME) },
    schema: [],
    messages: {
      loop: "This reduce chains promises and cannot stop early. If a turn needs the one before it, write a for...of loop with await and leave it with return or break. If not, send one request for all items, or run them together with a limit.",
    },
  },
  createOnce(context) {
    return {
      before() {
        return isGeneratedFile({ filename: context.filename, cwd: context.cwd }, context.sourceCode.text) ? false : undefined;
      },
      CallExpression(node) {
        const callee = unwrapExpression(node.callee);
        if (callee.type !== "MemberExpression" || !/^reduce(?:Right)?$/u.test(getPropertyName(callee) ?? "")) return;
        const callback = callbackOf(node.arguments[0], context.sourceCode);
        if (callback !== null && chainsPromises(callback, context.sourceCode)) context.report({ node: callee.property, messageId: "loop" });
      },
    };
  },
});

function callbackOf(argument: Node | undefined, source: SourceCode): Callback | null {
  if (argument === undefined) return null;
  const value = unwrapExpression(argument);
  if (value.type === "ArrowFunctionExpression" || value.type === "FunctionExpression") return value;
  if (value.type !== "Identifier") return null;
  const local = stableConstInitializer(source, value);
  return local === null ? stableFunctionDeclaration(source, value) : callbackOf(local.value, source);
}

/** An async callback that reads its first argument as a plain value belongs to a stream, which awaits it itself. */
function chainsPromises(callback: Callback, source: SourceCode): boolean {
  const [accumulator] = callback.params;
  if (accumulator === undefined) return callback.async;
  if (accumulator.type !== "Identifier") return false;
  const reads = source.getDeclaredVariables(callback).find(({ identifiers }) => identifiers.some((identifier) => identifier === accumulator))
    ?.references ?? [];
  return callback.async && reads.length === 0 || reads.some(({ identifier }) => isPromiseUse(identifier));
}

function isPromiseUse(identifier: Node): boolean {
  const value = outerExpression(identifier);
  const parent = parentOf(value);
  if (parent?.type === "AwaitExpression") return true;
  if (parent?.type === "ArrayExpression") return isPromiseGroup(parentOf(parent));
  if (parent?.type !== "MemberExpression" || parent.object !== value) return false;
  const method = getPropertyName(parent) ?? "";
  const call = parentOf(parent);
  return CHAIN_METHODS.has(method) || method === "catch" && call?.type === "CallExpression" && isPromiseUse(call);
}

/** `Promise.all([previous, next])` and its siblings. */
function isPromiseGroup(call: Node | null): boolean {
  return call?.type === "CallExpression" && call.callee.type === "MemberExpression" &&
    call.callee.object.type === "Identifier" && call.callee.object.name === "Promise";
}
