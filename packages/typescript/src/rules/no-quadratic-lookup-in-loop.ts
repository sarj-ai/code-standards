/**
 * @fileoverview no-quadratic-lookup-in-loop — Hoist repeated Array includes() or find() lookups out of loops into a Set or Map.
 */

import { defineRule, type ESTree, type Identifier, type Node, type SourceCode } from "../types.js";
import { forEachAstChild, parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { stableConstInitializer } from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName } from "../utils/static-string.js";
import { type TsrsFile, tsrsServices, type TsrsServices } from "../utils/tsrs-services.js";

const NAME = "no-quadratic-lookup-in-loop";
const SUMMARY = "Hoist repeated Array includes() or find() lookups out of loops into a Set or Map.";
const SMALL_LITERAL_LIMIT = 8;
const LOOKUP_METHODS: ReadonlySet<string> = new Set(["includes", "find"]);
const LOOP_TYPES: ReadonlySet<string> = new Set([
  "DoWhileStatement", "ForInStatement", "ForOfStatement", "ForStatement", "WhileStatement",
]);
const ITERATION_CALLBACK_METHODS: ReadonlySet<string> = new Set([
  "every", "filter", "find", "findIndex", "flatMap", "forEach", "map", "reduce", "reduceRight", "some",
]);

interface IterationContext {
  readonly node: Node;
  readonly iterable: Node | null;
}

interface LookupCandidate {
  readonly call: ESTree.CallExpression;
  readonly receiver: Node;
  readonly method: "includes" | "find";
  readonly name: string;
}

function isSmallStaticArray(node: Node, sourceCode: Readonly<SourceCode>, depth = 0): boolean {
  return staticNodeArrayLength(node, sourceCode, depth) !== null;
}

function staticNodeArrayLength(node: Node, sourceCode: Readonly<SourceCode>, depth: number): number | null {
  if (depth > 3) return null;
  const value = unwrapExpression(node);
  if (value.type === "ArrayExpression") return staticArrayLength(value, sourceCode, depth);
  if (value.type === "Identifier") {
    const local = stableConstInitializer(sourceCode, value);
    return local !== null ? staticNodeArrayLength(local.value, sourceCode, depth + 1) : null;
  }
  if (value.type === "CallExpression" && !value.optional) {
    const [first, extra] = value.arguments;
    const callee = unwrapExpression(value.callee);
    if (
      first !== undefined &&
      extra === undefined &&
      callee.type === "MemberExpression" &&
      !callee.optional &&
      getPropertyName(callee) === "freeze" &&
      unwrapExpression(callee.object).type === "Identifier" &&
      (unwrapExpression(callee.object) as Identifier).name === "Object" &&
      first.type !== "SpreadElement"
    ) {
      return staticNodeArrayLength(first, sourceCode, depth + 1);
    }
  }
  return null;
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

function isInsideNode(child: Node, container: Node | null | undefined): boolean {
  return (
    container !== null &&
    container !== undefined &&
    container.range[0] <= child.range[0] &&
    child.range[1] <= container.range[1]
  );
}

function enclosingIteration(node: Node): IterationContext | null {
  for (let current = parentOf(node); current !== null; current = parentOf(current)) {
    if (LOOP_TYPES.has(current.type)) return loopIteration(node, current);
    if (current.type === "ArrowFunctionExpression" || current.type === "FunctionExpression") {
      return callbackIteration(current);
    }
    if (current.type === "FunctionDeclaration") return null;
  }
  return null;
}

function loopIteration(node: Node, loop: Node): IterationContext | null {
  const body = (loop as { body?: Node }).body;
  if (!isInsideNode(node, body)) return null;
  const iterable = loop.type === "ForOfStatement" ? loop.right : null;
  return { node: loop, iterable };
}

function callbackIteration(fn: Node): IterationContext | null {
  const outer = parentOf(fn);
  if (outer?.type !== "CallExpression" || outer.arguments[0] !== fn) return null;
  const callee = unwrapExpression(outer.callee);
  if (callee.type !== "MemberExpression" || callee.optional) return null;
  const method = getPropertyName(callee);
  return method !== null && ITERATION_CALLBACK_METHODS.has(method) ? { node: fn, iterable: callee.object } : null;
}

function rootIdentifier(node: Node): Identifier | null {
  let current = unwrapExpression(node);
  while (current.type === "MemberExpression") {
    if (current.computed) return null;
    current = unwrapExpression(current.object);
  }
  return current.type === "Identifier" ? current : null;
}

function isEqualityFindPredicate(argument: Node, sourceCode: Readonly<SourceCode>): boolean {
  const fn = unwrapExpression(argument);
  if (
    (fn.type !== "ArrowFunctionExpression" && fn.type !== "FunctionExpression") ||
    fn.async ||
    fn.generator ||
    fn.params.length !== 1 ||
    fn.params[0]?.type !== "Identifier"
  ) {
    return false;
  }
  const paramName = fn.params[0].name;
  let body: Node | null = fn.body;
  if (body?.type === "BlockStatement") {
    if (body.body.length !== 1 || body.body[0]?.type !== "ReturnStatement" || body.body[0].argument === null) {
      return false;
    }
    body = body.body[0].argument;
  }
  if (body === null) return false;
  const expr = unwrapExpression(body);
  if (expr.type !== "BinaryExpression" || (expr.operator !== "===" && expr.operator !== "==")) return false;
  const leftIsKey = isParamKeyAccess(expr.left, paramName) && !referencesParam(expr.right, paramName, sourceCode);
  const rightIsKey = isParamKeyAccess(expr.right, paramName) && !referencesParam(expr.left, paramName, sourceCode);
  return leftIsKey || rightIsKey;
}

function isParamKeyAccess(node: Node, paramName: string): boolean {
  let current = unwrapExpression(node);
  if (current.type === "Identifier") return current.name === paramName;
  while (current.type === "MemberExpression" && !current.computed) {
    current = unwrapExpression(current.object);
  }
  return current.type === "Identifier" && current.name === paramName;
}

function referencesParam(node: Node, paramName: string, sourceCode: Readonly<SourceCode>): boolean {
  if (node.type === "Identifier" && node.name === paramName) return true;
  return forEachAstChild(node, sourceCode.visitorKeys, (child) => {
    if (child.type === "MemberExpression" && !child.computed) {
      return referencesParam(child.object, paramName, sourceCode);
    }
    return referencesParam(child, paramName, sourceCode);
  });
}

function areArrays(file: TsrsFile, nodes: readonly Node[]): boolean[] {
  const types = file.typesOf(nodes);
  const present = types.filter((type) => type !== undefined);
  const arrays = file.batch(present.map((type) => file.checker.isArrayType.gen(type)));
  let next = 0;
  return types.map((type) => type !== undefined && arrays[next++] === true);
}

export default defineRule({
  meta: {
    type: "suggestion",
    docs: { description: SUMMARY, url: docsUrl(NAME) },
    schema: [],
    messages: {
      quadraticIncludes:
        "Linear `.includes()` lookup on array `{{name}}` inside an iteration is O(n*m). Hoist `new Set({{name}})` before the loop for O(1) membership checks.",
      quadraticFind:
        "Linear `.find()` key lookup on array `{{name}}` inside an iteration is O(n*m). Index `{{name}}` into a `Map` before the loop for O(1) lookups.",
    },
  },
  createOnce(context) {
    let sourceCode: SourceCode;
    let tsrs: TsrsServices | null = null;
    let candidates: LookupCandidate[] = [];

    function checkCall(node: ESTree.CallExpression): void {
      if (node.optional || node.arguments.length === 0) return;
      const callee = unwrapExpression(node.callee);
      if (callee.type !== "MemberExpression" || callee.optional || callee.computed) return;
      const method = getPropertyName(callee);
      if (method === null || !LOOKUP_METHODS.has(method)) return;
      const [firstArg] = node.arguments;
      if (
        firstArg === undefined ||
        firstArg.type === "SpreadElement" ||
        (method === "find" && !isEqualityFindPredicate(firstArg, sourceCode))
      ) {
        return;
      }
      const iteration = enclosingIteration(node);
      if (iteration === null) return;
      const receiver = unwrapExpression(callee.object);
      if (
        isSmallStaticArray(receiver, sourceCode) ||
        (iteration.iterable !== null && isSmallStaticArray(iteration.iterable, sourceCode))
      ) {
        return;
      }
      const root = rootIdentifier(receiver);
      if (root === null) return;
      const binding = findVariable(sourceCode.getScope(root), root.name);
      const defNode = binding?.defs[0]?.node;
      if (
        (defNode !== undefined && isInsideNode(defNode, iteration.node)) ||
        binding?.references.some((reference) => reference.isWrite() && isInsideNode(reference.identifier, iteration.node)) === true
      ) {
        return;
      }
      candidates.push({
        call: node,
        receiver,
        method: method as "includes" | "find",
        name: sourceCode.getText(receiver),
      });
    }

    return {
      before(): boolean {
        candidates = [];
        tsrs = tsrsServices(context);
        if (tsrs === null) return false;
        sourceCode = context.sourceCode;
        const file = { filename: context.filename, cwd: context.cwd };
        return !isTestFile(file) && !isGeneratedFile(file, sourceCode.text);
      },
      CallExpression: checkCall,
      "Program:exit"() {
        if (tsrs === null || candidates.length === 0) return;
        const results = tsrs.run((file) => areArrays(file, candidates.map((candidate) => candidate.receiver)));
        if (results === null) return;
        for (const [index, candidate] of candidates.entries()) {
          if (results[index] !== true) continue;
          context.report({
            node: candidate.call,
            messageId: candidate.method === "includes" ? "quadraticIncludes" : "quadraticFind",
            data: { name: candidate.name },
          });
        }
      },
    };
  },
});
