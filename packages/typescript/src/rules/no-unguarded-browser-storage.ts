/**
 * @fileoverview no-unguarded-browser-storage — warn when nothing catches the error that browser storage throws while it is blocked or full.
 */

import { defineRule, type ESTree, type Node, type SourceCode, type TsVariable } from "../types.js";
import { forEachOwnAstChild, isFunction, outerExpression, parentOf, unwrapChain } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isStoryFile, isTestFile } from "../utils/paths.js";
import { declaredBinding, type FunctionNode, privateFunctionBinding } from "../utils/private-function.js";
import { getPropertyName, isUnshadowedGlobal } from "../utils/static-string.js";

const NAME = "no-unguarded-browser-storage";
const SUMMARY = "Handle browser storage that is blocked or full where you read or write it.";
const STORAGES: ReadonlySet<string> = new Set(["localStorage", "sessionStorage"]);
const WINDOWS: ReadonlySet<string> = new Set(["globalThis", "self", "window"]);
const WRITES: ReadonlySet<string> = new Set(["clear", "removeItem", "setItem"]);
const METHODS: ReadonlySet<string> = new Set(["getItem", "key", ...WRITES]);
const LISTINGS: ReadonlySet<string> = new Set(["entries", "keys", "values"]);
/** These call their argument at once, so a `try` around them catches its error. */
const RUNS_AT_ONCE: ReadonlySet<string> = new Set([
  "every", "filter", "find", "findIndex", "findLast", "flatMap", "flushSync", "forEach", "map", "reduce", "some", "sort", "toSorted",
]);
/** React and the browser call the argument of these later, and nobody catches its error. */
const RUNS_ON_ITS_OWN =
  /^(?:addEventListener|memo|forwardRef|queueMicrotask|requestAnimationFrame|requestIdleCallback|setInterval|setTimeout|startTransition|use(?:[A-Z]\w*)?)$/u;
const STATE_SETTER = /^set[A-Z]/u;
const COMPONENT_OR_HOOK = /^(?:[A-Z]|use[A-Z])/u;

export default defineRule({
  meta: {
    type: "problem",
    docs: { description: SUMMARY, url: docsUrl(NAME) },
    schema: [],
    messages: {
      unguardedStorage:
        "`{{access}}` throws when the browser blocks storage, and a write also throws when storage is full. Nothing catches that here, so the code after it does not run, and an error during rendering replaces the page. Wrap the access in `try`, and in `catch` go on without the saved value. If the user expects the value to be kept, say that it was not saved.",
    },
  },
  createOnce(context) {
    let reported: Set<Node | null>;
    return {
      before() {
        const { text } = context.sourceCode;
        if (!text.includes("localStorage") && !text.includes("sessionStorage")) return false;
        reported = new Set();
        const file = { filename: context.filename, cwd: context.cwd };
        return !isTestFile(file) && !isStoryFile(file) && !isGeneratedFile(file, text);
      },
      CallExpression(node) {
        const source = context.sourceCode;
        const access = storageAccess(node, source);
        if (access === null) return;
        const owner = runningFunction(node);
        if (reported.has(owner) || !escapes(node, source, new Set())) return;
        reported.add(owner);
        context.report({ node, messageId: "unguardedStorage", data: { access } });
      },
    };
  },
});

function storageAccess(call: ESTree.CallExpression, source: SourceCode): string | null {
  const callee = unwrapChain(call.callee);
  if (callee.type !== "MemberExpression") return null;
  const method = getPropertyName(callee);
  if (method === null) return null;
  const storage = storageName(callee.object, source);
  if (storage !== null) return METHODS.has(method) ? `${storage}.${method}` : null;
  const [listed] = call.arguments;
  const object = unwrapChain(callee.object);
  if (object.type !== "Identifier" || object.name !== "Object" || !LISTINGS.has(method) || listed === undefined) return null;
  const listedStorage = storageName(listed, source);
  return listedStorage === null ? null : `Object.${method}(${listedStorage})`;
}

function storageName(node: Node, source: SourceCode): string | null {
  const value = unwrapChain(node);
  if (value.type === "Identifier") return STORAGES.has(value.name) && isUnshadowedGlobal(source, value) ? value.name : null;
  if (value.type !== "MemberExpression") return null;
  const owner = unwrapChain(value.object);
  const name = getPropertyName(value);
  return name !== null && STORAGES.has(name) && owner.type === "Identifier" && WINDOWS.has(owner.name) && isUnshadowedGlobal(source, owner)
    ? name
    : null;
}

function escapes(node: Node, source: SourceCode, seen: Set<Node>): boolean {
  let current = node;
  for (let parent = parentOf(current); parent !== null; parent = parentOf(current)) {
    if (parent.type === "TryStatement" && parent.block === current && parent.handler !== null) return false;
    // A field or a static block runs with its class, whose construction this does not follow.
    if (parent.type === "PropertyDefinition" || parent.type === "AccessorProperty" || parent.type === "StaticBlock") return false;
    if (isFunction(current)) {
      const call = immediateCall(current);
      if (call === null) return functionEscapes(current, source, seen);
      current = call;
    } else {
      current = parent;
    }
  }
  return true;
}

function runningFunction(node: Node): Node | null {
  for (let current = parentOf(node); current !== null; current = parentOf(current)) {
    if (isFunction(current) && immediateCall(current) === null) return current;
  }
  return null;
}

function immediateCall(node: FunctionNode): ESTree.CallExpression | null {
  if (node.async || node.generator) return null;
  const outer = outerExpression(node);
  const parent = parentOf(outer);
  if (parent?.type !== "CallExpression") return null;
  return parent.callee === outer || RUNS_AT_ONCE.has(calledName(parent)) ? parent : null;
}

function functionEscapes(node: FunctionNode, source: SourceCode, seen: Set<Node>): boolean {
  if (seen.has(node)) return false;
  seen.add(node);
  // The error becomes a rejection, which the caller handles.
  if (node.async || node.generator) return false;
  if (isPassedOn(node)) {
    const memoized = memoizedBinding(node, source);
    return memoized !== null && isCalled(memoized) ? bindingEscapes(memoized, node, source, seen) : runsOnItsOwn(node);
  }
  const name = functionName(node);
  if (name !== null && COMPONENT_OR_HOOK.test(name)) return true;
  const binding = privateFunctionBinding(node, source);
  if (binding !== null) return bindingEscapes(binding, node, source, seen);
  // A function without a result can only report the failure by throwing, so its callers may catch it.
  return isExported(node) && returnsValue(node);
}

function bindingEscapes(binding: TsVariable, node: FunctionNode, source: SourceCode, seen: Set<Node>): boolean {
  return binding.references.some(({ identifier, init }) => {
    if (init === true) return false;
    const use = parentOf(identifier);
    if (use?.type === "CallExpression" && use.callee === identifier) return escapes(use, source, seen);
    const exported = use?.type === "ExportSpecifier" || use?.type === "ExportDefaultDeclaration";
    return exported ? returnsValue(node) : runsOnItsOwn(identifier);
  });
}

function memoizedBinding(node: FunctionNode, source: SourceCode): TsVariable | null {
  const call = parentOf(outerExpression(node));
  if (call?.type !== "CallExpression" || calledName(call) !== "useCallback") return null;
  const declarator = parentOf(call);
  const list = declarator?.type === "VariableDeclarator" ? parentOf(declarator) : null;
  return declarator?.type === "VariableDeclarator" && list !== null ? declaredBinding(list, declarator.id, source) ?? null : null;
}

function isCalled(binding: TsVariable): boolean {
  return binding.references.some(({ identifier }) => {
    const use = parentOf(identifier);
    return use?.type === "CallExpression" && use.callee === identifier;
  });
}

function isPassedOn(node: FunctionNode): boolean {
  const parent = parentOf(outerExpression(node))?.type;
  return parent === "CallExpression" || parent === "JSXExpressionContainer";
}

function runsOnItsOwn(value: Node): boolean {
  const outer = outerExpression(value);
  const parent = parentOf(outer);
  if (parent?.type === "JSXExpressionContainer") return true;
  if (parent?.type !== "CallExpression" || parent.callee === outer) return false;
  // `client.setQueryData(key, fn)` runs its function at once, unlike a React state setter.
  return RUNS_ON_ITS_OWN.test(calledName(parent)) || (parent.callee.type === "Identifier" && STATE_SETTER.test(parent.callee.name));
}

function calledName(call: ESTree.CallExpression): string {
  const callee = unwrapChain(call.callee);
  if (callee.type === "Identifier") return callee.name;
  return callee.type === "MemberExpression" ? getPropertyName(callee) ?? "" : "";
}

function functionName(node: FunctionNode): string | null {
  if (node.id) return node.id.name;
  const parent = parentOf(node);
  return parent?.type === "VariableDeclarator" && parent.id.type === "Identifier" ? parent.id.name : null;
}

function isExported(node: FunctionNode): boolean {
  const parent = parentOf(node);
  const declaration = parent?.type === "VariableDeclarator" ? parentOf(parent) : node;
  const container = declaration === null ? undefined : parentOf(declaration)?.type;
  return container === "ExportNamedDeclaration" || container === "ExportDefaultDeclaration";
}

function returnsValue(node: FunctionNode): boolean {
  if (node.body === null) return false;
  if (node.body.type !== "BlockStatement") return isResult(node.body);
  const visit = (child: Node): boolean =>
    (child.type === "ReturnStatement" && child.argument !== null && isResult(child.argument)) ||
    (!isFunction(child) && forEachOwnAstChild(child, visit));
  return visit(node.body);
}

function isResult(node: Node): boolean {
  const value = unwrapChain(node);
  switch (value.type) {
    case "CallExpression":
      return !WRITES.has(calledName(value));
    case "ConditionalExpression":
      return isResult(value.consequent) || isResult(value.alternate);
    case "LogicalExpression":
      return isResult(value.right);
    case "UnaryExpression":
      return value.operator !== "void";
    case "Identifier":
      return value.name !== "undefined";
    default:
      return true;
  }
}
