/** @fileoverview _settling-helper — prove without types that a call can't reject, following helpers through this package's imports. */

import { dirname } from "node:path";

import type { ESTree, Identifier, Node, SourceCode } from "../types.js";
import { forEachOwnAstChild, isFunction, unwrapExpression } from "../utils/ast.js";
import { hasLocalValueBinding } from "../utils/has-local-value-binding.js";
import { isConstDeclaration } from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName } from "../utils/static-string.js";
import { importBinding } from "./_import-binding.js";
import { importedConstant, importedFunction, type ModuleBindings } from "./_module-bindings.js";
import { findPackageRoot } from "./_shadcn-project.js";
import { type FunctionNode, patternNames } from "./_syntax-shape.js";

/** Finds the helper that a name (or frozen object property) stands for. */
type Resolve = (name: Identifier | ESTree.ThisExpression, property?: string) => Helper | null;

interface Helper {
  readonly node: FunctionNode;
  readonly resolve: Resolve;
}

interface Position {
  readonly resolve: Resolve;
  readonly verdicts: Map<Node, { readonly canThrow: boolean; readonly canReturnPromise: boolean }>;
  /** What the helper assigns to each name it declares, or the declaration itself when that isn't known. */
  readonly locals: ReadonlyMap<string, readonly Node[]>;
}

const PLAIN: ReadonlySet<string> = new Set([
  "ArrayExpression", "ArrowFunctionExpression", "AwaitExpression", "BinaryExpression", "Literal", "ObjectExpression", "TemplateLiteral", "UnaryExpression",
]);

export function contains(node: Node, found: (child: Node) => boolean, scope: "current-function" | "all-functions" = "current-function"): boolean {
  return found(node) || forEachOwnAstChild(node, (child) => (scope === "all-functions" || !isFunction(child)) && contains(child, found, scope));
}

export function rethrows(handler: ESTree.CatchClause | null): boolean {
  return handler === null || contains(handler.body, (child) => child.type === "ThrowStatement");
}

/** `new Promise((resolve) => setTimeout(resolve, ms))` has no path to a rejection. */
export function isTimerDelay(node: ESTree.NewExpression): boolean {
  const [executor] = node.arguments;
  if (node.callee.type !== "Identifier" || node.callee.name !== "Promise" || executor === undefined || !isFunction(executor)) return false;
  const [resolve, reject] = executor.params;
  const statement = executor.body?.type === "BlockStatement" && executor.body.body.length === 1 ? executor.body.body[0] : executor.body;
  const timer = statement?.type === "ExpressionStatement" ? statement.expression : statement;
  if (resolve?.type !== "Identifier" || reject !== undefined || timer?.type !== "CallExpression") return false;
  const [callback] = timer.arguments;
  return timer.callee.type === "Identifier" && timer.callee.name === "setTimeout" &&
    callback?.type === "Identifier" && callback.name === resolve.name;
}

/** Whether every helper behind an awaited call catches its own failures. */
export function callSettles(call: ESTree.CallExpression, filename: string, sourceCode: SourceCode): boolean {
  const packageRoot = findPackageRoot(dirname(filename));
  const resolve: Resolve = (name, property) => {
    if (name.type === "ThisExpression") return null;
    const imported = importBinding(sourceCode, name);
    if (imported !== null) {
      if (packageRoot === null || imported.namespace) return null;
      return property === undefined
        ? moduleHelper(importedFunction({ path: filename, packageRoot }, imported))
        : moduleMemberHelper(importedConstant({ path: filename, packageRoot }, imported), property);
    }
    const definition = findVariable(sourceCode.getScope(name), name.name)?.defs[0];
    const declarator = definition?.type === "Variable" && isConstDeclaration(definition.parent)
      ? (definition.node as ESTree.VariableDeclarator) : null;
    const value = declarator?.id.type === "Identifier" ? declarator.init
      : definition?.type === "FunctionName" ? definition.node : null;
    if (property !== undefined) {
      return value == null ? null : memberHelper(value, property, resolve, (object) => hasLocalValueBinding(sourceCode, object));
    }
    const node = value?.type === "CallExpression" && /^(?:React\.)?useCallback$/u.test(sourceCode.getText(value.callee)) ? value.arguments[0] : value;
    return node != null && isFunction(node) ? { node, resolve } : null;
  };
  return !callRejects(call, { resolve, verdicts: new Map(), locals: new Map() });
}

function moduleHelper(found: ReturnType<typeof importedFunction>): Helper | null {
  return found === null ? null : { node: found.node, resolve: moduleResolve(found.module) };
}

function moduleMemberHelper(found: ReturnType<typeof importedConstant>, property: string): Helper | null {
  return found === null
    ? null
    : memberHelper(found.node, property, moduleResolve(found.module), (object) => found.module.byName.has(object.name));
}

function moduleResolve(module: ModuleBindings): Resolve {
  const resolve: Resolve = (target, property) => {
    if (target.type === "ThisExpression") return null;
    const binding = module.byName.get(target.name);
    if (binding === undefined || binding.kind === "other") return null;
    if (binding.kind === "import") {
      if (binding.imported === "*") return null;
      return property === undefined
        ? moduleHelper(importedFunction(module, binding))
        : moduleMemberHelper(importedConstant(module, binding), property);
    }
    if (property !== undefined) {
      return binding.kind === "constant" ? moduleMemberHelper({ node: binding.node, module }, property) : null;
    }
    return binding.kind === "function" ? { node: binding.node, resolve } : null;
  };
  return resolve;
}

function memberHelper(
  init: Node,
  property: string,
  resolve: Resolve,
  isShadowed: (object: Identifier) => boolean,
): Helper | null {
  const member = frozenMember(init, property, isShadowed);
  if (member === null) return null;
  const helper = isFunction(member) ? { node: member, resolve }
    : member.type === "Identifier" ? resolve(member) : null;
  if (helper === null || helper.node.type === "ArrowFunctionExpression") return helper;
  const selfResolve: Resolve = (name, memberProperty) => (name.type === "ThisExpression"
    ? (memberProperty === undefined ? null : memberHelper(init, memberProperty, resolve, isShadowed))
    : helper.resolve(name, memberProperty));
  return { node: helper.node, resolve: selfResolve };
}

// Reads a static, non-accessor property from an unshadowed `Object.freeze({ ... })` literal, rejecting later spreads or dynamic keys.
function frozenMember(init: Node, property: string, isShadowed: (object: Identifier) => boolean): Node | null {
  const call = unwrapExpression(init);
  if (call.type !== "CallExpression" || call.optional || call.arguments.length !== 1) return null;
  const callee = unwrapExpression(call.callee);
  if (callee.type !== "MemberExpression" || callee.optional || getPropertyName(callee) !== "freeze") return null;
  const owner = unwrapExpression(callee.object);
  if (owner.type !== "Identifier" || owner.name !== "Object" || isShadowed(owner)) return null;
  const [first] = call.arguments;
  if (first === undefined || first.type === "SpreadElement") return null;
  const object = unwrapExpression(first);
  if (object.type !== "ObjectExpression") return null;
  let matched: Extract<Node, { type: "Property" }> | null = null;
  for (const entry of object.properties) {
    if (entry.type === "SpreadElement") {
      matched = null;
      continue;
    }
    const key = getPropertyName(entry);
    if (key === null) {
      matched = null;
      continue;
    }
    if (key === property) matched = entry;
  }
  return matched !== null && matched.kind === "init" ? unwrapExpression(matched.value) : null;
}

/** Judges each helper once. One that is still being judged, as in a cycle, counts as able to reject. */
function verdict({ node, resolve }: Helper, verdicts: Position["verdicts"]) {
  const known = verdicts.get(node);
  if (known !== undefined) return known;
  verdicts.set(node, { canThrow: true, canReturnPromise: true });
  const { body } = node;
  const locals = localValues(node);
  const position: Position = {
    resolve: (name, property) => (name.type === "Identifier" && locals.has(name.name) ? null : resolve(name, property)),
    verdicts,
    locals,
  };
  const result = {
    canThrow: node.generator || body === null || [...node.params, body].some((part) => throws(part, position, false)),
    canReturnPromise: body?.type === "BlockStatement"
      ? contains(body, (child) => child.type === "ReturnStatement" && child.argument !== null && !isPlain(child.argument, position))
      : body !== null && !isPlain(body, position),
  };
  verdicts.set(node, result);
  return result;
}

/** What a helper assigns to each name it declares, or the pattern that binds the name when the value is not its own. */
export function localValues({ params, body }: FunctionNode): Position["locals"] {
  const locals = new Map<string, Node[]>();
  const bind = (pattern: Node, value: Node | null = pattern): void => {
    for (const name of patternNames(pattern)) locals.set(name, [...locals.get(name) ?? [], ...value === null ? [] : [pattern.type === "Identifier" ? value : pattern]]);
  };
  for (const parameter of params) bind(parameter);
  if (body !== null) contains(body, (node) => {
    if (node.type === "VariableDeclarator") bind(node.id, node.init);
    else if (node.type === "AssignmentExpression" && patternNames(node.left).some((name) => locals.has(name))) bind(node.left, node.right);
    else if (node.type === "ForOfStatement") bind(node.left);
    else if (node.type === "CatchClause" && node.param !== null) bind(node.param);
    else if (node.type === "FunctionDeclaration" && node.id !== null) bind(node.id);
    return false;
  }, "all-functions");
  return locals;
}

/** Whether a failure in `node` leaves the helper. `isCaught` is set inside a `try` whose `catch` doesn't throw. */
function throws(node: Node, position: Position, isCaught: boolean): boolean {
  if (isFunction(node)) return false;
  if (node.type === "TryStatement") {
    return throws(node.block, position, isCaught || !rethrows(node.handler)) ||
      [node.handler, node.finalizer].some((part) => part !== null && throws(part, position, isCaught));
  }
  return (!isCaught && throwsHere(node, position)) || forEachOwnAstChild(node, (child) => throws(child, position, isCaught));
}

function throwsHere(node: Node, position: Position): boolean {
  if (node.type === "ThrowStatement" || (node.type === "ForOfStatement" && node.await)) return true;
  if (node.type === "AwaitExpression") {
    const value = unwrapExpression(node.argument);
    return value.type === "NewExpression" ? !isTimerDelay(value) : value.type !== "CallExpression" || callRejects(value, position);
  }
  if (node.type !== "CallExpression") return false;
  const helper = resolveCallee(unwrapExpression(node.callee), position.resolve);
  return getPropertyName(node.callee) === "parse" || (helper !== null && !helper.node.async && verdict(helper, position.verdicts).canThrow);
}

function callRejects(call: ESTree.CallExpression, { resolve, verdicts }: Position): boolean {
  const callee = unwrapExpression(call.callee);
  const [handler] = call.arguments;
  const helper = resolveCallee(callee, resolve) ??
    (getPropertyName(callee) === "catch" && handler !== undefined && isFunction(handler) ? { node: handler, resolve } : null);
  return helper === null || verdict(helper, verdicts).canThrow || verdict(helper, verdicts).canReturnPromise;
}

function resolveCallee(callee: Node, resolve: Resolve): Helper | null {
  if (callee.type === "Identifier") return resolve(callee);
  if (callee.type !== "MemberExpression" || callee.optional || callee.computed || callee.property.type !== "Identifier") return null;
  const object = unwrapExpression(callee.object);
  return object.type === "Identifier" || object.type === "ThisExpression"
    ? resolve(object, callee.property.name) : null;
}

/** Whether a returned value is no promise that rejects outside the `try` around it. `parse` throws at once, inside it. */
function isPlain(node: Node, position: Position): boolean {
  const value = plainExpression(node);
  if (value.type === "ConditionalExpression") return isPlain(value.consequent, position) && isPlain(value.alternate, position);
  if (value.type === "LogicalExpression") return (value.operator === "&&" || isPlain(value.left, position)) && isPlain(value.right, position);
  if (value.type === "NewExpression") return value.callee.type !== "Identifier" || value.callee.name !== "Promise" || isTimerDelay(value);
  if (value.type === "CallExpression") return getPropertyName(value.callee) === "parse" || !callRejects(value, position);
  if (value.type === "MemberExpression") return isData(value.object, position);
  if (value.type === "Identifier") return value.name === "undefined" || assignsOnly(value.name, position, isPlain);
  return PLAIN.has(value.type);
}

/** Whether a value comes from an `await` or a `safeParse`, so that its properties are plain too. */
function isData(node: Node, position: Position): boolean {
  const value = plainExpression(node);
  if (value.type === "MemberExpression") return isData(value.object, position);
  if (value.type === "Identifier") return assignsOnly(value.name, position, isData);
  return value.type === "AwaitExpression" || (value.type === "CallExpression" && getPropertyName(value.callee) === "safeParse");
}

/** Judges the values of a local name, without following a second name. */
function assignsOnly(name: string, position: Position, test: typeof isPlain): boolean {
  const values = position.locals.get(name) ?? [];
  return values.length > 0 && values.every((value) => test(value, { ...position, locals: new Map() }));
}

function plainExpression(node: Node): Node {
  const value = unwrapExpression(node);
  return value.type === "ChainExpression" ? unwrapExpression(value.expression) : value;
}
