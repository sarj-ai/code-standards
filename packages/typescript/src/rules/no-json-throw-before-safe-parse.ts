/** @fileoverview no-json-throw-before-safe-parse — broken JSON must reach the failure branch of `safeParse`, not throw in front of it. */

import { defineRule, type ESTree, type Node, type SourceCode, type TsVariable } from "../types.js";
import { isErasedExpression, isFunction, outerExpression, parentOf, unwrapChain } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { calleeName } from "../utils/logging.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { type FunctionNode, privateFunctionBinding } from "../utils/private-function.js";
import { enclosingFunction, isConstDeclaration, localValue, stableConstInitializer, typeOnlyReference } from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName, isUnshadowedGlobal, scopedStaticString } from "../utils/static-string.js";
import { goesOnAfterFailure } from "./_goes-on-after-failure.js";
import { importBinding } from "./_import-binding.js";
import { contains } from "./_settling-helper.js";
import { zodFactory } from "./_zod-schema.js";

const NAME = "no-json-throw-before-safe-parse";
const SAFE_PARSE: ReadonlySet<string | null> = new Set(["safeParse", "safeParseAsync"]);
const BODY_CLASS = /(?:Request|Response)$/u;
/** These run their callback after the code around them has finished. */
const DEFERRING: ReadonlySet<string | null> = new Set([
  "addEventListener", "addListener", "on", "once", "queueMicrotask", "requestAnimationFrame", "setImmediate", "setInterval", "setTimeout",
]);

type DecodeKind = "body" | "text";

function decodeKind(node: ESTree.CallExpression, source: SourceCode): DecodeKind | null {
  const callee = unwrapChain(node.callee);
  if (callee.type !== "MemberExpression") return null;
  const receiver = unwrapChain(callee.object);
  const method = getPropertyName(callee);
  const [text] = node.arguments;
  if (method === "parse" && receiver.type === "Identifier" && receiver.name === "JSON" && isUnshadowedGlobal(source, receiver)) {
    return text === undefined || isValidJson(text, source) ? null : "text";
  }
  return method === "json" && text === undefined && mayBeBody(receiver, source) ? "body" : null;
}

function safeParses(decoded: Node, isReady: boolean, source: SourceCode): readonly ESTree.CallExpression[] {
  let node = decoded;
  let parent = parentOf(node);
  while (parent !== null && (isErasedExpression(parent) || parent.type === "ChainExpression" || parent.type === "AwaitExpression")) {
    isReady ||= parent.type === "AwaitExpression";
    node = parent;
    parent = parentOf(node);
  }
  if (parent?.type === "CallExpression") return isReady && parseInput(parent, source) === node ? [parent] : [];
  if (parent?.type !== "VariableDeclarator" || parent.id.type !== "Identifier" || !isConstDeclaration(parentOf(parent))) return [];
  const owner = enclosingFunction(parent);
  const reads = valueReads(findVariable(source.getScope(parent.id), parent.id.name));
  const parses = reads.map((read) => enclosingFunction(read) === owner ? safeParses(read, isReady, source) : []);
  return parses.every((calls) => calls.length > 0) ? parses.flat() : [];
}

function parseInput(call: ESTree.CallExpression, source: SourceCode): Node | null {
  if (SAFE_PARSE.has(zodFactory(call.callee, source))) return call.arguments[1] ?? null;
  const callee = unwrapChain(call.callee);
  return callee.type === "MemberExpression" && SAFE_PARSE.has(getPropertyName(callee)) ? call.arguments[0] ?? null : null;
}

function valueReads(variable: TsVariable | null): readonly Node[] {
  return variable === null ? [] : variable.references
    .filter((reference) => reference.init !== true && !typeOnlyReference(reference)).map(({ identifier }) => identifier);
}

function isValidJson(text: Node, source: SourceCode): boolean {
  const node = unwrapChain(text);
  if (node.type === "ConditionalExpression") return isValidJson(node.consequent, source) && isValidJson(node.alternate, source);
  if (node.type === "LogicalExpression") return isValidJson(node.left, source) && isValidJson(node.right, source);
  const value = node.type === "Identifier" ? unwrapChain(stableConstInitializer(source, node)?.value ?? node) : node;
  if (value.type === "CallExpression") return /^JSON\s*\.\s*stringify$/u.test(source.getText(value.callee));
  return scopedStaticString(value, source) !== null;
}

function mayBeBody(receiver: Node, source: SourceCode): boolean {
  if (receiver.type === "ThisExpression" || receiver.type === "Super" || importBinding(source, receiver) !== null) return false;
  const value = receiver.type === "Identifier" ? localValue(source, receiver) : receiver;
  const origin = value === null ? null : unwrapChain(value);
  return origin?.type !== "ObjectExpression" &&
    (origin?.type !== "NewExpression" || BODY_CLASS.test(calleeName(origin.callee) ?? ""));
}

/** Where an error goes: into a `catch`, to the callers of a function, or out of this file. */
type Destination = "caught" | "open" | FunctionNode;

const CAUGHT = new WeakMap<FunctionNode, boolean>();

function isCaught(decode: Node, source: SourceCode): boolean {
  const first = destination(decode, "error");
  const pending = [first];
  const functions = new Set<FunctionNode>();
  for (const next of pending) {
    if (next === "caught" || (next !== "open" && (CAUGHT.get(next) === true || functions.has(next)))) continue;
    if (next === "open" || CAUGHT.has(next)) {
      if (typeof first !== "string") CAUGHT.set(first, false);
      return false;
    }
    functions.add(next);
    pending.push(...callers(next, source));
  }
  for (const node of functions) CAUGHT.set(node, true);
  return true;
}

function destination(start: Node, thrown: "error" | "result" | "promise"): Destination {
  let kind = thrown;
  let hasLeft = false;
  for (let child = start, parent = parentOf(child); parent !== null; child = parent, parent = parentOf(parent)) {
    if (isFunction(parent)) return parent;
    if (parent.type === "AwaitExpression") kind = "error";
    hasLeft ||= kind === "promise" && parent.type === "ReturnStatement";
    const isTried = !hasLeft && parent.type === "TryStatement" && parent.block === child && parent.handler !== null;
    if (isTried || (kind !== "error" && handlesRejection(child, parent))) return "caught";
  }
  return "open";
}

function handlesRejection(promise: Node, parent: Node): boolean {
  if (parent.type === "CallExpression") return parent.callee !== promise && calleeName(parent.callee) === "allSettled";
  const call = parentOf(parent);
  if (parent.type !== "MemberExpression" || call?.type !== "CallExpression" || call.callee !== parent) return false;
  const name = getPropertyName(parent);
  return (name === "catch" && call.arguments.length > 0) || (name === "then" && call.arguments.length > 1);
}

function callers(node: FunctionNode, source: SourceCode): readonly Destination[] {
  const thrown = node.async ? "promise" : "result";
  if (isCallPart(node)) return [destination(outerCall(node), thrown)];
  const uses = [...valueReads(privateFunctionBinding(node, source)), ...privateMethodReads(node)];
  return uses.length === 0 ? ["open"] : uses.map((use) => {
    const user = outerCall(use);
    if (user.type.startsWith("Export")) return "open";
    return user.type === "CallExpression" && unwrapChain(user.callee) === use ? destination(user, thrown) : "caught";
  });
}

function privateMethodReads(node: FunctionNode): readonly Node[] {
  const member = parentOf(node);
  const body = member === null ? null : parentOf(member);
  if (member?.type !== "MethodDefinition" || body === null) return [];
  const { accessibility, key } = member;
  if (key.type !== "PrivateIdentifier" && (accessibility !== "private" || key.type !== "Identifier")) return [];
  const reads: Node[] = [];
  contains(body, (child) => {
    if (child.type === "MemberExpression" && child.property.type === key.type && child.property.name === key.name) reads.push(child);
    return false;
  }, "all-functions");
  return reads;
}

function outerCall(node: Node): Node {
  return parentOf(outerExpression(node)) ?? node;
}

function isCallPart(node: Node): boolean {
  const value = outerExpression(node);
  const call = parentOf(value);
  if (call?.type !== "CallExpression" && call?.type !== "NewExpression") return false;
  return call.callee === value || !DEFERRING.has(calleeName(call.callee));
}

export default defineRule({
  meta: {
    type: "problem",
    docs: { description: "Let broken JSON reach the failure branch of `safeParse` instead of throwing before it runs.", url: docsUrl(NAME) },
    schema: [],
    messages: {
      body: "`{{decode}}` throws on a broken body before `safeParse` runs, so the failure branch below is skipped. Write `await {{decode}}.catch(() => undefined)`: the schema then rejects `undefined`, unless it accepts a missing value.",
      text: "`JSON.parse` throws on broken text before `safeParse` runs, so the failure branch below is skipped. Decode in a `try` whose `catch` takes that branch, or in the schema: `z.string().transform(…)` that calls `ctx.addIssue` in its `catch`, then `.pipe(schema)`.",
    },
  },
  createOnce(context) {
    return {
      before() {
        const file = { filename: context.filename, cwd: context.cwd };
        if (!context.sourceCode.text.includes("safeParse") || isTestFile(file) || isGeneratedFile(file, context.sourceCode.text)) return false;
        return undefined;
      },
      CallExpression(node) {
        const source = context.sourceCode;
        const kind = decodeKind(node, source);
        if (kind === null) return;
        const parses = safeParses(node, kind === "text", source);
        if (parses.length === 0 || isCaught(node, source) || !parses.every((parse) => goesOnAfterFailure(parse, source))) return;
        const code = source.getText(node).replaceAll(/\s+/gu, " ");
        context.report({ node, messageId: kind, data: { decode: code.length > 60 ? "response.json()" : code } });
      },
    };
  },
});
