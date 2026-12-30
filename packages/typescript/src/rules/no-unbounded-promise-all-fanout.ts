/**
 * @fileoverview no-unbounded-promise-all-fanout — Bound concurrency on Promise.all(items.map(...)) fanout instead of launching unbounded parallel work.
 */

import { defineRule, type ESTree, type Node, type SourceCode } from "../types.js";
import { forEachAstChild, parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { enclosingFunction, stableConstInitializer } from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName } from "../utils/static-string.js";

const NAME = "no-unbounded-promise-all-fanout";
const SUMMARY = "Bound concurrency on Promise.all(items.map(...)) fanout instead of launching unbounded parallel work.";
const SMALL_LITERAL_LIMIT = 10;
const PROMISE_FANOUT_METHODS: ReadonlySet<string> = new Set(["all", "allSettled"]);
const OBJECT_COLLECTION_METHODS: ReadonlySet<string> = new Set(["keys", "values", "entries"]);
const NON_EXPANDING_ARRAY_METHODS: ReadonlySet<string> = new Set([
  "filter",
  "map",
  "reverse",
  "sort",
  "toReversed",
  "toSorted",
]);
const LIMITER_CALL_RE =
  /(?:^|_)(?:limit|pLimit|limiter|semaphore|pool|throttle|runLimited|withConcurrency|withLimit|withSemaphore|concurrencyLimit|rateLimit|acquire|schedule)$/iu;
const LIMITER_RECEIVER_RE = /(?:limit|limiter|semaphore|pool|queue|throttle)/iu;
const LIMITER_MEMBER_METHODS: ReadonlySet<string> = new Set(["acquire", "add", "enqueue", "run", "schedule"]);
const CHUNK_NAME_RE = /(?:^|_)(?:chunk|chunks|batch|batches|page|pages|window|slice|slices|bucket|buckets)$/iu;
const CHUNK_SUFFIX_RE = /(?:Chunk|Chunks|Batch|Batches|Page|Pages|Window|Slice|Slices|Bucket|Buckets)$/u;

function isSmallStaticArray(node: Node, sourceCode: Readonly<SourceCode>, depth = 0): boolean {
  if (depth > 3) return false;
  const value = unwrapExpression(node);
  if (value.type === "ArrayExpression") return staticArrayLength(value, sourceCode, depth) !== null;
  if (value.type === "ConditionalExpression") {
    return (
      isSmallStaticArray(value.consequent, sourceCode, depth + 1) &&
      isSmallStaticArray(value.alternate, sourceCode, depth + 1)
    );
  }
  if (value.type === "Identifier") {
    const local = stableConstInitializer(sourceCode, value);
    return local !== null && isSmallStaticArray(local.value, sourceCode, depth + 1);
  }
  return value.type === "CallExpression" && !value.optional && isSmallStaticCall(value, sourceCode, depth);
}

function staticArrayLength(
  node: ESTree.ArrayExpression,
  sourceCode: Readonly<SourceCode>,
  depth: number,
): number | null {
  let total = 0;
  for (const element of node.elements) {
    if (element === null || element.type !== "SpreadElement") {
      total += 1;
    } else {
      const spreadLen = staticNodeArrayLength(element.argument, sourceCode, depth + 1);
      if (spreadLen === null) return null;
      total += spreadLen;
    }
    if (total > SMALL_LITERAL_LIMIT) return null;
  }
  return total;
}

function staticNodeArrayLength(node: Node, sourceCode: Readonly<SourceCode>, depth: number): number | null {
  if (depth > 3) return null;
  const value = unwrapExpression(node);
  if (value.type === "ArrayExpression") return staticArrayLength(value, sourceCode, depth);
  if (value.type === "Identifier") {
    const local = stableConstInitializer(sourceCode, value);
    return local !== null ? staticNodeArrayLength(local.value, sourceCode, depth + 1) : null;
  }
  return null;
}

function isSmallStaticCall(call: ESTree.CallExpression, sourceCode: Readonly<SourceCode>, depth: number): boolean {
  const callee = unwrapExpression(call.callee);
  if (callee.type !== "MemberExpression" || callee.optional) return false;
  const method = getPropertyName(callee);
  if (method === "slice") return true;
  const target = unwrapExpression(callee.object);
  if (method !== null && NON_EXPANDING_ARRAY_METHODS.has(method)) {
    return isSmallStaticArray(target, sourceCode, depth + 1);
  }
  const first = call.arguments[0];
  if (target.type !== "Identifier" || first === undefined || first.type === "SpreadElement") return false;
  if (target.name === "Array" && method === "from") return isSmallStaticArray(first, sourceCode, depth + 1);
  if (target.name === "Object" && OBJECT_COLLECTION_METHODS.has(method ?? "")) {
    return isSmallStaticObject(first, sourceCode, depth + 1);
  }
  return target.name === "Object" && method === "freeze" && isSmallStaticArray(first, sourceCode, depth + 1);
}

function isSmallStaticObject(node: Node, sourceCode: Readonly<SourceCode>, depth: number): boolean {
  if (depth > 3) return false;
  const value = unwrapExpression(node);
  if (value.type === "ObjectExpression") {
    return (
      value.properties.length <= SMALL_LITERAL_LIMIT &&
      value.properties.every((property) => property.type === "Property")
    );
  }
  if (value.type === "Identifier") {
    const local = stableConstInitializer(sourceCode, value);
    return local !== null && isSmallStaticObject(local.value, sourceCode, depth + 1);
  }
  return false;
}

function unwrapCollectionSource(node: Node): Node {
  const value = unwrapExpression(node);
  if (
    value.type === "ArrayExpression" &&
    value.elements.length === 1 &&
    value.elements[0]?.type === "SpreadElement"
  ) {
    return unwrapExpression(value.elements[0].argument);
  }
  return value;
}

function isChunkedLoopReceiver(
  call: ESTree.CallExpression,
  receiver: Node,
  sourceCode: Readonly<SourceCode>,
): boolean {
  const unwrapped = unwrapCollectionSource(receiver);
  if (isSliceCall(unwrapped)) return true;
  if (unwrapped.type !== "Identifier") return false;
  const binding = findVariable(sourceCode.getScope(unwrapped), unwrapped.name);
  const definition = binding?.defs[0]?.node;
  const owner = enclosingFunction(call);
  for (let current = parentOf(call); current !== null && current !== owner; current = parentOf(current)) {
    if (current.type === "ForOfStatement") {
      const boundInLoopHead =
        definition !== undefined &&
        current.left.range[0] <= definition.range[0] &&
        definition.range[1] <= current.left.range[1];
      if (boundInLoopHead && (isChunkName(unwrapped.name) || iterableSuggestsChunking(current.right))) {
        return true;
      }
    }
    if (
      (current.type === "ForStatement" || current.type === "WhileStatement" || current.type === "ForOfStatement") &&
      definition?.type === "VariableDeclarator" &&
      current.body.range[0] <= definition.range[0] &&
      definition.range[1] <= current.body.range[1] &&
      definition.init !== null &&
      isSliceCall(definition.init)
    ) {
      return true;
    }
  }
  return false;
}

function isSliceCall(node: Node): boolean {
  const value = unwrapExpression(node);
  if (value.type !== "CallExpression" || value.optional) return false;
  const callee = unwrapExpression(value.callee);
  return callee.type === "MemberExpression" && !callee.optional && getPropertyName(callee) === "slice";
}

function isChunkName(name: string): boolean {
  return CHUNK_NAME_RE.test(name) || CHUNK_SUFFIX_RE.test(name);
}

function iterableSuggestsChunking(node: Node): boolean {
  const value = unwrapExpression(node);
  if (value.type === "Identifier") return isChunkName(value.name);
  if (value.type === "MemberExpression") {
    const prop = getPropertyName(value);
    return prop !== null && isChunkName(prop);
  }
  if (value.type === "CallExpression") {
    const callee = unwrapExpression(value.callee);
    if (callee.type === "Identifier") return /chunk|batch|paginate|partition|window/iu.test(callee.name);
    if (callee.type === "MemberExpression") {
      const prop = getPropertyName(callee);
      return prop !== null && /chunk|batch|paginate|partition|window/iu.test(prop);
    }
  }
  return false;
}

function callbackUsesLimiter(node: Node, sourceCode: Readonly<SourceCode>): boolean {
  if (isLimiterCall(node)) return true;
  return forEachAstChild(node, sourceCode.visitorKeys, (child) => callbackUsesLimiter(child, sourceCode));
}

function isLimiterCall(node: Node): boolean {
  if (node.type !== "CallExpression") return false;
  const callee = unwrapExpression(node.callee);
  if (callee.type === "Identifier") return LIMITER_CALL_RE.test(callee.name);
  if (callee.type !== "MemberExpression") return false;
  const method = getPropertyName(callee);
  if (method !== null && LIMITER_CALL_RE.test(method)) return true;
  const receiver = unwrapExpression(callee.object);
  return (
    method !== null &&
    LIMITER_MEMBER_METHODS.has(method) &&
    receiver.type === "Identifier" &&
    LIMITER_RECEIVER_RE.test(receiver.name)
  );
}

function isGlobalPromise(node: Node, sourceCode: Readonly<SourceCode>): boolean {
  const value = unwrapExpression(node);
  if (value.type !== "Identifier" || value.name !== "Promise") return false;
  return (findVariable(sourceCode.getScope(value), "Promise")?.defs.length ?? 0) === 0;
}

export default defineRule({
  meta: {
    type: "suggestion",
    docs: { description: SUMMARY, url: docsUrl(NAME) },
    schema: [],
    messages: {
      unboundedFanout:
        "Unbounded `Promise.{{method}}(...map(...))` fanout launches one concurrent operation per element. Bound concurrency with a limiter/pool or process fixed-size chunks.",
    },
  },
  createOnce(context) {
    return {
      before() {
        const file = { filename: context.filename, cwd: context.cwd };
        return !isTestFile(file) && !isGeneratedFile(file, context.sourceCode.text);
      },
      CallExpression(node: ESTree.CallExpression) {
        if (node.optional || node.arguments.length !== 1) return;
        const callee = unwrapExpression(node.callee);
        if (callee.type !== "MemberExpression" || callee.optional) return;
        const method = getPropertyName(callee);
        if (method === null || !PROMISE_FANOUT_METHODS.has(method) || !isGlobalPromise(callee.object, context.sourceCode)) {
          return;
        }
        const [argument] = node.arguments;
        if (argument === undefined || argument.type === "SpreadElement") return;
        const mapped = unwrapExpression(argument);
        if (mapped.type !== "CallExpression" || mapped.optional || mapped.arguments.length === 0) return;
        const mapCallee = unwrapExpression(mapped.callee);
        if (mapCallee.type !== "MemberExpression" || mapCallee.optional || getPropertyName(mapCallee) !== "map") return;
        const [callback] = mapped.arguments;
        if (callback === undefined || callback.type === "SpreadElement") return;
        const receiver = unwrapCollectionSource(mapCallee.object);
        if (
          isSmallStaticArray(receiver, context.sourceCode) ||
          isChunkedLoopReceiver(node, receiver, context.sourceCode) ||
          callbackUsesLimiter(callback, context.sourceCode)
        ) {
          return;
        }
        context.report({ node, messageId: "unboundedFanout", data: { method } });
      },
    };
  },
});
