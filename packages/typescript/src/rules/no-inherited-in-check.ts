/**
 * @fileoverview no-inherited-in-check — prefer `Object.hasOwn` over `key in table` for dynamic string keys on plain objects.
 *
 * Syntax drops private identifiers, static literals, templates and `+` concatenations whose fixed
 * text cannot match any `Object.prototype` property, provably null-prototype or custom-prototype
 * tables (`Object.create(nonObjectProto)`, `new Proxy(...)`, `Proxy.revocable(...)`,
 * `{ __proto__: customProto }`, `Object.prototype`), and keys drawn directly from own keys of the
 * same unmodified table. Types then verify in one batched tsrs run that the key admits open
 * `string` (excluding safe primitive/literal stringifications) and the target is a plain object
 * rather than a primitive, unconstrained/non-indexed type parameter, built-in collection/host
 * object, array/tuple, class instance, callable, or method/accessor-bearing interface.
 */

import type { Checker, Symbol as TsrsSymbol, Type } from "tsrs/sync";

import { defineRule, type ESTree, type Identifier, type Node, type SourceCode } from "../types.js";
import { contains, forEachAstChild, isErasedExpression, isFunction, outerExpression, parentOf, unwrapChain, unwrapExpression } from "../utils/ast.js";
import { declarationNode, type NativeAst, type NativeSync, type NativeTypes, nativeTypes, type TsNode } from "../utils/checked-native-source.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isScriptFile, isStoryFile, isTestFile } from "../utils/paths.js";
import { enclosingFunction, localValue, stableFunction, stableValueBinding } from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName, staticString } from "../utils/static-string.js";
import { tsrsServices } from "../utils/tsrs-services.js";
import { hasPrototypeMutation, isNullPrototypeTable, isUnshadowedGlobalMember } from "./_inherited-table.js";

const NAME = "no-inherited-in-check";

const OBJECT_PROTOTYPE_KEYS: readonly string[] = [
  "constructor",
  "toString",
  "valueOf",
  "hasOwnProperty",
  "isPrototypeOf",
  "propertyIsEnumerable",
  "toLocaleString",
  "__proto__",
  "__defineGetter__",
  "__defineSetter__",
  "__lookupGetter__",
  "__lookupSetter__",
];
const OBJECT_PROTOTYPE_KEY_SET: ReadonlySet<string> = new Set(OBJECT_PROTOTYPE_KEYS);

const ENTRY_METHOD = /^(?:every|filter|find|findLast|flatMap|forEach|map|some)$/u;
const REDUCE_METHOD = /^(?:reduce|reduceRight)$/u;
const OWN_KEYS_METHOD = /^(?:getOwnPropertyNames|keys)$/u;
const PRESERVING_KEY_METHOD = /^(?:filter|reverse|slice|sort|toReversed|toSorted)$/u;
const NULL_PROTO_WRAPPER = /^(?:assign|defineProperties|defineProperty|freeze|preventExtensions|seal)$/u;
const WRAPPED_DEFAULT_LIB_ALIASES: ReadonlySet<string> = new Set([
  "Omit",
  "Partial",
  "Pick",
  "Readonly",
  "Required",
]);
const PURE_CONVERTERS: ReadonlySet<string> = new Set(["Boolean", "Number", "String"]);
const SIDE_EFFECT_NODE_TYPES: ReadonlySet<string> = new Set([
  "AssignmentExpression",
  "AwaitExpression",
  "CallExpression",
  "NewExpression",
  "TaggedTemplateExpression",
  "UpdateExpression",
  "YieldExpression",
]);
const LOOP_NODE_TYPES: ReadonlySet<string> = new Set([
  "DoWhileStatement",
  "ForInStatement",
  "ForOfStatement",
  "ForStatement",
  "WhileStatement",
]);

type OwnKeyKind = "entries" | "keys";
type SymbolVerdict = "check" | "reject";

interface DeletionSite {
  readonly node: Node;
  readonly target: Node;
}

interface MutationTrackers {
  readonly deletions: readonly DeletionSite[];
  readonly memberWrites: readonly ESTree.AssignmentExpression[];
}

interface TargetCaches {
  readonly target: Map<Type, boolean>;
  readonly openString: Map<Type, boolean>;
}

interface CandidateAnalysis {
  readonly node: ESTree.BinaryExpression;
  readonly leftTs: TsNode | undefined;
  readonly rightTs: TsNode | undefined;
  readonly stringArgTs: TsNode | undefined;
  readonly toStringRecvTs: TsNode | undefined;
  readonly templateExprTs: readonly (TsNode | undefined)[];
}

function isCandidate(
  node: ESTree.BinaryExpression,
  mutations: MutationTrackers,
  source: SourceCode,
): boolean {
  const left = unwrapExpression(node.left);
  if (left.type === "PrivateIdentifier" || left.type === "Literal" || isSyntacticallySafeKey(left, node, mutations, source)) {
    return false;
  }
  return !isNullPrototypeTable(node.right, source) &&
    !isCustomPrototypeOrProxy(node.right, source, new Set()) &&
    !isObjectPrototypeRef(node.right, source, new Set());
}

function isSyntacticallySafeKey(
  left: Node,
  node: ESTree.BinaryExpression,
  mutations: MutationTrackers,
  source: SourceCode,
): boolean {
  if (left.type === "TemplateLiteral") {
    return left.expressions.length === 0 || !templateCanMatchObjectPrototype(left);
  }
  const resolved = followLocalExpression(left, source);
  if (resolved.type === "TemplateLiteral" && resolved.expressions.length > 0 && !templateCanMatchObjectPrototype(resolved)) {
    return true;
  }
  const concatParts = concatQuasis(resolved, source);
  if (concatParts !== null && !quasisCanMatchObjectPrototype(concatParts)) return true;
  return left.type === "Identifier" && isOwnKeyOfTable(left, node, mutations, source);
}

function followLocalExpression(node: Node, source: SourceCode): Node {
  const seen = new Set<Node>();
  let current = unwrapExpression(node);
  while (current.type === "Identifier" && !seen.has(current)) {
    seen.add(current);
    const initial = localValue(source, current);
    if (initial === null) return current;
    current = unwrapExpression(initial);
  }
  return current;
}

function concatQuasis(node: Node, source: SourceCode): readonly string[] | null {
  if (node.type !== "BinaryExpression" || node.operator !== "+") return null;
  const quasis = [""];
  appendConcatParts(node, source, quasis, new Set());
  return quasis;
}

function appendConcatParts(node: Node, source: SourceCode, quasis: string[], seen: Set<Node>): void {
  const value = unwrapExpression(node);
  if (value.type === "BinaryExpression" && value.operator === "+") {
    appendConcatParts(value.left, source, quasis, seen);
    appendConcatParts(value.right, source, quasis, seen);
    return;
  }
  const text = staticStringOrConst(value, source, seen);
  if (text !== null) {
    quasis[quasis.length - 1] = (quasis.at(-1) ?? "") + text;
    return;
  }
  quasis.push("");
}

function staticStringOrConst(node: Node, source: SourceCode, seen: Set<Node>): string | null {
  const direct = staticString(node);
  if (direct !== null) return direct;
  if (node.type !== "Identifier" || seen.has(node)) return null;
  seen.add(node);
  const initial = localValue(source, node);
  return initial === null ? null : staticStringOrConst(unwrapExpression(initial), source, seen);
}

function templateCanMatchObjectPrototype(template: ESTree.TemplateLiteral): boolean {
  return quasisCanMatchObjectPrototype(template.quasis.map((quasi) => quasi.value.cooked ?? quasi.value.raw));
}

function quasisCanMatchObjectPrototype(quasis: readonly string[]): boolean {
  const [first, second] = quasis;
  if (first !== undefined && second === undefined) return OBJECT_PROTOTYPE_KEY_SET.has(first);
  const last = quasis.at(-1) ?? "";
  const middle = quasis.slice(1, -1);
  return OBJECT_PROTOTYPE_KEYS.some((name) => matchesQuasis(name, first ?? "", last, middle));
}

function matchesQuasis(name: string, first: string, last: string, middle: readonly string[]): boolean {
  if (!name.startsWith(first) || !name.endsWith(last)) return false;
  let pos = first.length;
  const end = name.length - last.length;
  if (pos > end) return false;
  for (const part of middle) {
    const found = name.indexOf(part, pos);
    if (found === -1 || found + part.length > end) return false;
    pos = found + part.length;
  }
  return true;
}

function isOwnKeyOfTable(
  key: Identifier,
  checkNode: ESTree.BinaryExpression,
  mutations: MutationTrackers,
  source: SourceCode,
): boolean {
  if (hasTableMutation(checkNode, mutations, source)) return false;
  const originKey = followIdentifierAlias(key, source);
  const variable = findVariable(source.getScope(originKey), originKey.name);
  const definition = variable?.defs.length === 1 ? variable.defs[0] : undefined;
  if (
    variable === null ||
    definition === undefined ||
    !variable.references.every((ref) => !ref.isWrite() || ref.identifier === definition.name)
  ) {
    return false;
  }
  if (definition.type === "Variable" && definition.node.type === "VariableDeclarator") {
    const loop = parentOf(definition.node.parent);
    return loop?.type === "ForOfStatement" &&
      matchesKeyBinding(definition.node.id, definition.name, loop.right, checkNode.right, source);
  }
  return definition.type === "Parameter" && isFunction(definition.node) &&
    isCallbackOwnKey(definition.node, definition.name, checkNode.right, source);
}

function hasTableMutation(
  checkNode: ESTree.BinaryExpression,
  mutations: MutationTrackers,
  source: SourceCode,
): boolean {
  const checkOwner = enclosingFunction(checkNode);
  const loops = enclosingLoopsInFunction(checkNode, checkOwner);
  const hasDelete = mutations.deletions.some((deletion) =>
    deletionCanPrecede(deletion.node, checkNode, checkOwner, loops) &&
    sameTableReference(deletion.target, checkNode.right, source),
  );
  if (hasDelete) return true;
  if (unwrapExpression(checkNode.right).type !== "MemberExpression") return false;
  return mutations.memberWrites.some((write) => {
    const writeOwner = enclosingFunction(write);
    return (writeOwner === checkOwner || (writeOwner !== null && contains(writeOwner, checkNode))) &&
      sameTableReference(write.left, checkNode.right, source);
  });
}

function enclosingLoopsInFunction(node: Node, owner: Node | null): readonly Node[] {
  const loops: Node[] = [];
  for (let current = parentOf(node); current !== null && current !== owner; current = parentOf(current)) {
    if (LOOP_NODE_TYPES.has(current.type)) loops.push(current);
  }
  return loops;
}

function deletionCanPrecede(
  delNode: Node,
  checkNode: Node,
  checkOwner: Node | null,
  loops: readonly Node[],
): boolean {
  const delOwner = enclosingFunction(delNode);
  if (delOwner !== checkOwner && (delOwner === null || !contains(delOwner, checkNode))) return false;
  return delNode.range[0] < checkNode.range[0] || loops.some((loop) => contains(loop, delNode));
}

function followIdentifierAlias(identifier: Identifier, source: SourceCode): Identifier {
  const seen = new Set<Node>();
  let current = identifier;
  while (!seen.has(current)) {
    seen.add(current);
    const initial = localValue(source, current);
    if (initial === null) return current;
    const unwrapped = unwrapExpression(initial);
    if (unwrapped.type !== "Identifier") return current;
    current = unwrapped;
  }
  return current;
}

function isCallbackOwnKey(
  fn: ESTree.Function | ESTree.ArrowFunctionExpression,
  binding: Identifier,
  tableNode: Node,
  source: SourceCode,
): boolean {
  const wrapped = outerExpression(fn);
  const call = parentOf(wrapped);
  if (call?.type !== "CallExpression" || call.arguments[0] !== wrapped) return false;
  const callee = unwrapChain(call.callee);
  if (callee.type !== "MemberExpression") return false;
  const method = getPropertyName(callee);
  if (method === null) return false;
  const paramIndex = ENTRY_METHOD.test(method) ? 0 : (REDUCE_METHOD.test(method) ? 1 : -1);
  const param = paramIndex >= 0 ? fn.params[paramIndex] : undefined;
  return param !== undefined && matchesKeyBinding(param, binding, callee.object, tableNode, source);
}

function matchesKeyBinding(
  pattern: Node,
  binding: Identifier,
  collection: Node,
  tableNode: Node,
  source: SourceCode,
): boolean {
  if (pattern === binding) return isOwnKeysSource(collection, tableNode, source, "keys");
  if (pattern.type === "ArrayPattern" && pattern.elements[0] === binding) {
    return isOwnKeysSource(collection, tableNode, source, "entries");
  }
  return false;
}

function isOwnKeysSource(
  origin: Node,
  tableNode: Node,
  source: SourceCode,
  kind: OwnKeyKind,
): boolean {
  const seen = new Set<Node>();
  let current = unwrapChain(origin);
  while (true) {
    if (current.type === "Identifier") {
      if (seen.has(current)) return false;
      seen.add(current);
      const initial = localValue(source, current);
      if (initial === null) return false;
      current = unwrapChain(initial);
      continue;
    }
    if (current.type !== "CallExpression") return false;
    const callee = unwrapChain(current.callee);
    if (callee.type !== "MemberExpression") return false;
    const method = getPropertyName(callee);
    if (method === null) return false;
    if (isObjectOwnKeysCall(current, callee, method, tableNode, source, kind)) return true;
    if (!PRESERVING_KEY_METHOD.test(method)) return false;
    current = unwrapChain(callee.object);
  }
}

function isObjectOwnKeysCall(
  call: ESTree.CallExpression,
  callee: ESTree.MemberExpression,
  method: string,
  tableNode: Node,
  source: SourceCode,
  kind: OwnKeyKind,
): boolean {
  const isObjectCall = isUnshadowedGlobalMember(callee.object, "Object", source) &&
    (kind === "entries" ? method === "entries" : OWN_KEYS_METHOD.test(method));
  const isReflectCall = kind === "keys" && method === "ownKeys" &&
    isUnshadowedGlobalMember(callee.object, "Reflect", source);
  if (!isObjectCall && !isReflectCall) return false;
  const first = call.arguments[0];
  return first !== undefined && first.type !== "SpreadElement" && sameTableReference(first, tableNode, source);
}

function sameTableReference(left: Node, right: Node, source: SourceCode): boolean {
  const a = unwrapExpression(left);
  const b = unwrapExpression(right);
  if (a.type === "Identifier" && b.type === "Identifier") {
    const varA = findVariable(source.getScope(a), a.name);
    const varB = findVariable(source.getScope(b), b.name);
    return varA !== null && varA === varB && stableValueBinding(varA);
  }
  if (a.type === "ThisExpression" && b.type === "ThisExpression") {
    return enclosingThisOwner(a) === enclosingThisOwner(b);
  }
  if (a.type !== "MemberExpression" || b.type !== "MemberExpression" || a.optional || b.optional || a.computed !== b.computed) {
    return false;
  }
  const sameProperty = a.computed
    ? sameComputedKey(a.property, b.property, source)
    : getPropertyName(a) !== null && getPropertyName(a) === getPropertyName(b);
  return sameProperty && sameTableReference(a.object, b.object, source);
}

function enclosingThisOwner(node: Node): Node | null {
  for (let current = parentOf(node); current !== null; current = parentOf(current)) {
    if (current.type === "FunctionDeclaration" || current.type === "FunctionExpression") return current;
  }
  return null;
}

function sameComputedKey(left: Node, right: Node, source: SourceCode): boolean {
  const a = unwrapExpression(left);
  const b = unwrapExpression(right);
  if (a.type === "Literal" && b.type === "Literal") return a.raw === b.raw;
  if (a.type !== "Identifier" || b.type !== "Identifier") return false;
  const varA = findVariable(source.getScope(a), a.name);
  const varB = findVariable(source.getScope(b), b.name);
  return varA !== null && varA === varB && stableValueBinding(varA);
}

function isCustomPrototypeOrProxy(node: Node, source: SourceCode, seen: Set<Node>): boolean {
  const value = unwrapChain(node);
  if (seen.has(value)) return false;
  seen.add(value);
  if (value.type === "Identifier") return isCustomPrototypeIdentifier(value, source, seen);
  if (value.type === "NewExpression") return isUnshadowedGlobalMember(value.callee, "Proxy", source);
  if (value.type === "MemberExpression") {
    return getPropertyName(value) === "proxy" && isProxyRevocableCall(value.object, source, new Set());
  }
  if (value.type === "ObjectExpression") return hasCustomLiteralPrototype(value, source);
  return value.type === "CallExpression" && isCustomPrototypeCall(value, source, seen);
}

function isCustomPrototypeIdentifier(identifier: Identifier, source: SourceCode, seen: Set<Node>): boolean {
  const variable = findVariable(source.getScope(identifier), identifier.name);
  if (variable !== null) {
    if (hasObjectPrototypeSet(variable, source)) return false;
    if (hasCustomPrototypeSet(variable, source) || isDestructuredRevocableProxy(variable, source)) return true;
    if (hasPrototypeMutation(variable, source)) return false;
  }
  const initial = localValue(source, identifier);
  return initial !== null && isCustomPrototypeOrProxy(initial, source, seen);
}

function hasObjectPrototypeSet(variable: { readonly references: readonly { readonly identifier: Node }[] }, source: SourceCode): boolean {
  return variable.references.some(({ identifier }) => {
    const proto = setPrototypeArgFor(identifier, source);
    return proto !== null && (proto === "unknown" || isObjectPrototypeRef(proto, source, new Set()));
  });
}

function hasCustomPrototypeSet(variable: { readonly references: readonly { readonly identifier: Node }[] }, source: SourceCode): boolean {
  return variable.references.some(({ identifier }) => {
    const proto = setPrototypeArgFor(identifier, source);
    return proto !== null && proto !== "unknown" && !isObjectPrototypeRef(proto, source, new Set());
  });
}

function setPrototypeArgFor(identifier: Node, source: SourceCode): Node | "unknown" | null {
  const arg = outerExpression(identifier);
  const call = parentOf(arg);
  if (call?.type !== "CallExpression" || call.arguments[0] !== arg) return null;
  const callee = unwrapChain(call.callee);
  if (callee.type !== "MemberExpression" || getPropertyName(callee) !== "setPrototypeOf") return null;
  const isProtoSetter = isUnshadowedGlobalMember(callee.object, "Object", source) ||
    isUnshadowedGlobalMember(callee.object, "Reflect", source);
  if (!isProtoSetter) return null;
  const proto = call.arguments[1];
  return proto === undefined || proto.type === "SpreadElement" ? "unknown" : proto;
}

function isDestructuredRevocableProxy(
  variable: ReturnType<typeof findVariable>,
  source: SourceCode,
): boolean {
  if (variable === null || variable.defs.length !== 1 || !stableValueBinding(variable)) return false;
  const [def] = variable.defs;
  if (def?.type !== "Variable" || def.node.type !== "VariableDeclarator" ||
    def.node.id.type !== "ObjectPattern" || def.node.init === null) {
    return false;
  }
  const destructuresProxy = def.node.id.properties.some((prop) =>
    prop.type === "Property" && getPropertyName(prop) === "proxy" && prop.value === def.name,
  );
  return destructuresProxy && isProxyRevocableCall(def.node.init, source, new Set());
}

function isProxyRevocableCall(node: Node, source: SourceCode, seen: Set<Node>): boolean {
  const value = unwrapChain(node);
  if (seen.has(value)) return false;
  seen.add(value);
  if (value.type === "Identifier") {
    const initial = localValue(source, value);
    return initial !== null && isProxyRevocableCall(initial, source, seen);
  }
  if (value.type !== "CallExpression") return false;
  const callee = unwrapChain(value.callee);
  return callee.type === "MemberExpression" && getPropertyName(callee) === "revocable" &&
    isUnshadowedGlobalMember(callee.object, "Proxy", source);
}

function hasCustomLiteralPrototype(obj: ESTree.ObjectExpression, source: SourceCode): boolean {
  return obj.properties.some((property) =>
    property.type === "Property" && !property.computed && property.kind === "init" && !property.shorthand &&
    ((property.key.type === "Identifier" && property.key.name === "__proto__") ||
      (property.key.type === "Literal" && property.key.value === "__proto__")) &&
    !isObjectPrototypeRef(property.value, source, new Set()),
  );
}

function isCustomPrototypeCall(call: ESTree.CallExpression, source: SourceCode, seen: Set<Node>): boolean {
  const callee = unwrapChain(call.callee);
  if (callee.type === "MemberExpression" && isUnshadowedGlobalMember(callee.object, "Object", source)) {
    const method = getPropertyName(callee);
    const first = call.arguments[0];
    if (first === undefined || first.type === "SpreadElement") return false;
    if (method === "create") return !isObjectPrototypeRef(first, source, new Set());
    if (method === "setPrototypeOf") {
      const proto = call.arguments[1];
      return proto !== undefined && proto.type !== "SpreadElement" && !isObjectPrototypeRef(proto, source, new Set());
    }
    return method !== null && NULL_PROTO_WRAPPER.test(method) && isCustomPrototypeOrProxy(first, source, seen);
  }
  const fn = stableFunction(source, callee);
  return fn !== null && functionAlwaysReturnsCustomProto(fn, source, seen);
}

function functionAlwaysReturnsCustomProto(
  fn: ESTree.Function | ESTree.ArrowFunctionExpression,
  source: SourceCode,
  seen: Set<Node>,
): boolean {
  if (seen.has(fn) || fn.body === null) return false;
  seen.add(fn);
  if (fn.body.type !== "BlockStatement") return isCustomPrototypeOrProxy(fn.body, source, seen);
  const returns = collectFunctionReturns(fn.body, source);
  return returns.length > 0 && returns.every((expr) => expr !== null && isCustomPrototypeOrProxy(expr, source, seen));
}

function collectFunctionReturns(block: ESTree.BlockStatement, source: SourceCode): readonly (Node | null)[] {
  const returns: (Node | null)[] = [];
  const visit = (node: Node): void => {
    if (isFunction(node)) return;
    if (node.type === "ReturnStatement") {
      returns.push(node.argument);
      return;
    }
    forEachAstChild(node, source.visitorKeys, visit);
  };
  for (const statement of block.body) visit(statement);
  return returns;
}

function isObjectPrototypeRef(node: Node, source: SourceCode, seen: Set<Node>): boolean {
  const value = unwrapChain(node);
  if (seen.has(value)) return false;
  seen.add(value);
  if (value.type === "Identifier") {
    const initial = localValue(source, value);
    return initial !== null && isObjectPrototypeRef(initial, source, seen);
  }
  return value.type === "MemberExpression" && getPropertyName(value) === "prototype" &&
    isUnshadowedGlobalMember(value.object, "Object", source);
}

function findInheritedChecks(
  candidates: readonly ESTree.BinaryExpression[],
  source: SourceCode,
  native: NativeTypes,
): readonly ESTree.BinaryExpression[] {
  const analyses = candidates.map((node) => buildCandidateAnalysis(node, source, native));
  const tsNodes = collectUniqueTsNodes(analyses);
  if (tsNodes.length === 0) return [];
  const resolved = native.checker.getTypeAtLocation(tsNodes);
  const typeByNode = new Map<TsNode, Type>();
  for (let index = 0; index < tsNodes.length; index++) {
    const tsNode = tsNodes[index];
    const type = resolved[index];
    if (tsNode !== undefined && type !== undefined) typeByNode.set(tsNode, type);
  }
  const caches: TargetCaches = { target: new Map(), openString: new Map() };
  return analyses
    .filter((analysis) => isInheritedMatch(analysis, typeByNode, native, caches))
    .map(({ node }) => node);
}

function buildCandidateAnalysis(
  node: ESTree.BinaryExpression,
  source: SourceCode,
  native: NativeTypes,
): CandidateAnalysis {
  const arg = stringCallArg(node.left, source);
  const toStringRecv = toStringReceiver(node.left, source);
  const resolvedLeft = followLocalExpression(node.left, source);
  const templateExprTs = resolvedLeft.type === "TemplateLiteral" && resolvedLeft.expressions.length > 0
    ? resolvedLeft.expressions.map((expr) => native.outerNode(expr))
    : [];
  return {
    node,
    leftTs: native.outerNode(node.left),
    rightTs: native.outerNode(node.right),
    stringArgTs: arg === null ? undefined : native.outerNode(arg),
    toStringRecvTs: toStringRecv === null ? undefined : native.outerNode(toStringRecv),
    templateExprTs,
  };
}

function collectUniqueTsNodes(analyses: readonly CandidateAnalysis[]): readonly TsNode[] {
  const tsNodes: TsNode[] = [];
  const seen = new Set<TsNode>();
  const add = (tsNode: TsNode | undefined): void => {
    if (tsNode !== undefined && !seen.has(tsNode)) {
      seen.add(tsNode);
      tsNodes.push(tsNode);
    }
  };
  for (const analysis of analyses) {
    add(analysis.leftTs);
    add(analysis.rightTs);
    add(analysis.stringArgTs);
    add(analysis.toStringRecvTs);
    for (const exprTs of analysis.templateExprTs) add(exprTs);
  }
  return tsNodes;
}

function isInheritedMatch(
  analysis: CandidateAnalysis,
  typeByNode: ReadonlyMap<TsNode, Type>,
  native: NativeTypes,
  caches: TargetCaches,
): boolean {
  if (analysis.leftTs === undefined || analysis.rightTs === undefined) return false;
  const leftType = typeByNode.get(analysis.leftTs);
  const rightType = typeByNode.get(analysis.rightTs);
  if (leftType === undefined || rightType === undefined || isSafeTypedStringification(analysis, typeByNode, native.sync)) {
    return false;
  }
  return hasOpenString(leftType, native, new Set(), caches.openString) &&
    isPlainObjectTarget(rightType, native, caches);
}

function isSafeTypedStringification(
  analysis: CandidateAnalysis,
  typeByNode: ReadonlyMap<TsNode, Type>,
  sync: NativeSync,
): boolean {
  const argType = analysis.stringArgTs === undefined ? undefined : typeByNode.get(analysis.stringArgTs);
  if (argType !== undefined && isSafeStringifiedType(argType, sync)) return true;
  const recvType = analysis.toStringRecvTs === undefined ? undefined : typeByNode.get(analysis.toStringRecvTs);
  if (recvType !== undefined && isSafeToStringReceiver(recvType, sync)) return true;
  return analysis.templateExprTs.length > 0 && analysis.templateExprTs.every((exprTs) => {
    const exprType = exprTs === undefined ? undefined : typeByNode.get(exprTs);
    return exprType !== undefined && isSafeStringifiedType(exprType, sync);
  });
}

function stringCallArg(node: Node, source: SourceCode): Node | null {
  const value = followLocalExpression(node, source);
  if (value.type !== "CallExpression" || value.arguments.length !== 1) return null;
  const [arg] = value.arguments;
  if (arg === undefined || arg.type === "SpreadElement") return null;
  return isUnshadowedGlobalMember(value.callee, "String", source) ? arg : null;
}

function toStringReceiver(node: Node, source: SourceCode): Node | null {
  const value = followLocalExpression(node, source);
  if (
    value.type !== "CallExpression" ||
    value.optional ||
    value.arguments.length > 1 ||
    (value.arguments.length === 1 && !isSafeRadix(value.arguments[0]))
  ) {
    return null;
  }
  const callee = unwrapChain(value.callee);
  return callee.type === "MemberExpression" && !callee.optional && getPropertyName(callee) === "toString"
    ? callee.object
    : null;
}

function isSafeRadix(arg: Node | undefined): boolean {
  if (arg === undefined || arg.type === "SpreadElement") return false;
  const value = unwrapExpression(arg);
  return value.type === "Literal" && typeof value.value === "number" &&
    Number.isSafeInteger(value.value) && value.value >= 2 && value.value <= 16;
}

function isSafeStringifiedType(type: Type, sync: NativeSync): boolean {
  if (type.isErrorType()) return false;
  if (type.isStringLiteralType()) return !OBJECT_PROTOTYPE_KEY_SET.has(type.value);
  const { TypeFlags } = sync;
  const safe = TypeFlags.Number | TypeFlags.NumberLiteral | TypeFlags.BigInt | TypeFlags.BigIntLiteral |
    TypeFlags.Boolean | TypeFlags.BooleanLiteral | TypeFlags.ESSymbol | TypeFlags.UniqueESSymbol |
    TypeFlags.Null | TypeFlags.Undefined;
  if (type.isUnionType()) {
    const members = type.getTypes();
    return members.length > 0 && members.every((member) => isSafeStringifiedType(member, sync));
  }
  return (type.flags & safe) !== 0 && (type.flags & TypeFlags.StringLike) === 0;
}

function isSafeToStringReceiver(type: Type, sync: NativeSync): boolean {
  if (type.isErrorType()) return false;
  const { TypeFlags } = sync;
  const safe = TypeFlags.Number | TypeFlags.NumberLiteral | TypeFlags.BigInt | TypeFlags.BigIntLiteral |
    TypeFlags.Boolean | TypeFlags.BooleanLiteral | TypeFlags.ESSymbol | TypeFlags.UniqueESSymbol;
  if (type.isUnionType()) {
    const members = type.getTypes();
    return members.length > 0 && members.every((member) => isSafeToStringReceiver(member, sync));
  }
  return (type.flags & safe) !== 0 && (type.flags & TypeFlags.StringLike) === 0;
}

function hasOpenString(type: Type, native: NativeTypes, seen: Set<Type>, cache: Map<Type, boolean>): boolean {
  if (type.isErrorType()) return false;
  const cached = cache.get(type);
  if (cached !== undefined) return cached;
  if (seen.has(type)) return false;
  seen.add(type);
  const result = computeHasOpenString(type, native, seen, cache);
  seen.delete(type);
  if (seen.size === 0) cache.set(type, result);
  return result;
}

function computeHasOpenString(type: Type, native: NativeTypes, seen: Set<Type>, cache: Map<Type, boolean>): boolean {
  const { checker, sync } = native;
  if (type.flags === sync.TypeFlags.String || type.flags === sync.TypeFlags.Any) return true;
  if (type.isUnionType()) return type.getTypes().some((member) => hasOpenString(member, native, seen, cache));
  if (type.isTemplateLiteralType()) {
    return quasisCanMatchObjectPrototype(type.texts) &&
      type.getTypes().some((span) => hasOpenString(span, native, seen, cache));
  }
  if (type.isStringMappingType()) {
    const name = type.getSymbol()?.name;
    return (name === "Capitalize" || name === "Lowercase" || name === "Uncapitalize") &&
      hasOpenString(type.getTarget(), native, seen, cache);
  }
  if ((type.flags & (sync.TypeFlags.TypeParameter | sync.TypeFlags.IndexedAccess)) !== 0) {
    const constraint = checker.getBaseConstraintOfType(type);
    return constraint !== undefined && hasOpenString(constraint, native, seen, cache);
  }
  if (!type.isIntersectionType()) return false;
  const parts = type.getTypes();
  return parts.some((part) => hasOpenString(part, native, seen, cache)) &&
    parts.every((part) => hasOpenString(part, native, seen, cache) || isAutocompleteObjectPart(part, native));
}

function isAutocompleteObjectPart(part: Type, native: NativeTypes): boolean {
  const { checker, sync } = native;
  if ((part.flags & sync.TypeFlags.Object) === 0 || checker.getIndexInfosOfType(part).length > 0) return false;
  return checker.getPropertiesOfType(part).every((prop) => (prop.flags & sync.SymbolFlags.Optional) !== 0);
}

function isPlainObjectTarget(type: Type, native: NativeTypes, caches: TargetCaches): boolean {
  if (type.isErrorType() || (type.flags & native.sync.TypeFlags.Never) !== 0) return false;
  const cached = caches.target.get(type);
  if (cached !== undefined) return cached;
  const result = isPlainObjectMember(type, native, new Set(), caches, true);
  caches.target.set(type, result);
  return result;
}

function isPlainObjectMember(
  type: Type,
  native: NativeTypes,
  seen: Set<Type>,
  caches: TargetCaches,
  checkMembers: boolean,
): boolean {
  if (type.isErrorType()) return false;
  if (checkMembers) {
    const cached = caches.target.get(type);
    if (cached !== undefined) return cached;
  }
  if (seen.has(type)) return true;
  seen.add(type);
  const result = computePlainObjectMember(type, native, seen, caches, checkMembers);
  seen.delete(type);
  if (checkMembers && seen.size === 0) caches.target.set(type, result);
  return result;
}

function computePlainObjectMember(
  type: Type,
  native: NativeTypes,
  seen: Set<Type>,
  caches: TargetCaches,
  checkMembers: boolean,
): boolean {
  const { checker, sync } = native;
  const { TypeFlags } = sync;
  if ((type.flags & (TypeFlags.Any | TypeFlags.Unknown | TypeFlags.NonPrimitive)) !== 0) return true;
  if ((type.flags & TypeFlags.IndexedAccess) !== 0) {
    const constraint = checker.getBaseConstraintOfType(type);
    return constraint !== undefined && isPlainObjectMember(constraint, native, seen, caches, checkMembers);
  }
  if ((type.flags & TypeFlags.TypeParameter) !== 0) {
    const constraint = checker.getBaseConstraintOfType(type);
    return constraint !== undefined && isIndexedPlainConstraint(constraint, native, seen, caches);
  }
  if ((type.flags & (TypeFlags.Never | TypeFlags.Primitive | TypeFlags.VoidLike | TypeFlags.EnumLike | TypeFlags.Instantiable)) !== 0) {
    return false;
  }
  if (type.isUnionType()) {
    const members = type.getTypes().filter((member) => (member.flags & (TypeFlags.Null | TypeFlags.Undefined)) === 0);
    return members.length > 0 && members.every((member) => isPlainObjectMember(member, native, seen, caches, checkMembers));
  }
  if (type.isIntersectionType()) {
    const parts = type.getTypes();
    return parts.length > 0 && parts.every((part) => isPlainObjectMember(part, native, seen, caches, checkMembers));
  }
  return (type.flags & TypeFlags.Object) !== 0 && isPlainObjectType(type, native, seen, caches, checkMembers);
}

function isIndexedPlainConstraint(
  constraint: Type,
  native: NativeTypes,
  seen: Set<Type>,
  caches: TargetCaches,
): boolean {
  const { TypeFlags } = native.sync;
  if (constraint.isErrorType() || (constraint.flags & (TypeFlags.Any | TypeFlags.Unknown | TypeFlags.NonPrimitive)) !== 0) {
    return false;
  }
  if (constraint.isUnionType()) {
    const members = constraint.getTypes().filter((member) => (member.flags & (TypeFlags.Null | TypeFlags.Undefined)) === 0);
    return members.length > 0 && members.every((member) => isIndexedPlainConstraint(member, native, seen, caches));
  }
  if (constraint.isIntersectionType()) {
    const parts = constraint.getTypes();
    return parts.length > 0 &&
      parts.every((part) => isPlainObjectMember(part, native, seen, caches, true)) &&
      parts.some(hasIndexSignature);
  }
  return (constraint.flags & TypeFlags.Object) !== 0 &&
    hasIndexSignature(constraint) &&
    isPlainObjectType(constraint, native, seen, caches, true);
}

function hasIndexSignature(type: Type): boolean {
  return type.getStringIndexType() !== undefined || type.getNumberIndexType() !== undefined;
}

function isPlainObjectType(
  type: Type,
  native: NativeTypes,
  seen: Set<Type>,
  caches: TargetCaches,
  checkMembers: boolean,
): boolean {
  const { checker, sync } = native;
  if (
    checker.isArrayType(type) ||
    checker.isTupleType(type) ||
    checker.getSignaturesOfType(type, sync.SignatureKind.Call).length > 0 ||
    checker.getSignaturesOfType(type, sync.SignatureKind.Construct).length > 0 ||
    (type.isObjectType() && (type.objectFlags & sync.ObjectFlags.Class) !== 0) ||
    symbolTargetVerdict(type, native, seen, caches) === "reject" ||
    (checkMembers && hasNonPlainProperty(type, native))
  ) {
    return false;
  }
  if (!type.isClassOrInterface()) return true;
  const bases = type.getBaseTypes();
  return bases === undefined || bases.every((base) => isPlainObjectMember(base, native, seen, caches, false));
}

function symbolTargetVerdict(
  type: Type,
  native: NativeTypes,
  seen: Set<Type>,
  caches: TargetCaches,
): SymbolVerdict {
  const symbol = type.getSymbol();
  if (symbol === undefined) return "check";
  const { ast, checker, file, sync } = native;
  if (isClassOrModuleSymbol(symbol, ast, sync) || isMergedClassLikeSymbol(symbol, checker, sync)) return "reject";
  if (!file.isDefaultLibrarySymbol(symbol)) return "check";
  return isDefaultLibPlainUtility(type, symbol, native, seen, caches) ? "check" : "reject";
}

function isClassOrModuleSymbol(symbol: TsrsSymbol, ast: NativeAst, sync: NativeSync): boolean {
  const { Class, Interface, NamespaceModule, ValueModule } = sync.SymbolFlags;
  return (symbol.flags & Class) !== 0 ||
    ((symbol.flags & (ValueModule | NamespaceModule)) !== 0 && (symbol.flags & Interface) === 0) ||
    symbol.declarations.some((decl) => decl.kind === ast.SyntaxKind.ClassDeclaration || decl.kind === ast.SyntaxKind.ClassExpression);
}

function isMergedClassLikeSymbol(symbol: TsrsSymbol, checker: Checker, sync: NativeSync): boolean {
  const { BlockScopedVariable, Function, FunctionScopedVariable, Interface } = sync.SymbolFlags;
  if ((symbol.flags & Interface) === 0 || (symbol.flags & (FunctionScopedVariable | BlockScopedVariable | Function)) === 0) {
    return false;
  }
  const valueType = checker.getTypeOfSymbol(symbol);
  return !valueType.isErrorType() &&
    checker.getSignaturesOfType(valueType, sync.SignatureKind.Construct).length > 0;
}

function isDefaultLibPlainUtility(
  type: Type,
  symbol: TsrsSymbol,
  native: NativeTypes,
  seen: Set<Type>,
  caches: TargetCaches,
): boolean {
  const { ast, file } = native;
  const isMapped = type.isMappedType() ||
    (symbol.declarations.length > 0 && symbol.declarations.every((decl) => decl.kind === ast.SyntaxKind.MappedType));
  if (!isMapped) return false;
  const alias = type.getAliasSymbol();
  if (alias === undefined || !file.isDefaultLibrarySymbol(alias) || alias.name === "Record") return true;
  if (!WRAPPED_DEFAULT_LIB_ALIASES.has(alias.name)) return false;
  const [wrapped] = type.getAliasTypeArguments();
  return wrapped !== undefined && isPlainObjectMember(wrapped, native, seen, caches, true);
}

function hasNonPlainProperty(type: Type, native: NativeTypes): boolean {
  const { checker, sync } = native;
  if (type.isObjectType() && (type.objectFlags & sync.ObjectFlags.ObjectLiteral) !== 0) return false;
  const hasStringIndex = type.getStringIndexType() !== undefined;
  return checker.getPropertiesOfType(type).some((prop) => {
    if (OBJECT_PROTOTYPE_KEY_SET.has(prop.name)) return false;
    return isClassOrHostProperty(prop, native) ||
      (!(hasStringIndex && (prop.flags & sync.SymbolFlags.Optional) !== 0) && isPrototypeMethodSymbol(prop, native));
  });
}

function isClassOrHostProperty(prop: TsrsSymbol, native: NativeTypes): boolean {
  const { ast, checker, file } = native;
  const { GetAccessor, MappedType, Parameter, PropertyDeclaration, SetAccessor } = ast.SyntaxKind;
  const origins = prop.declarations.length > 0 ? [prop] : checker.getRootSymbols(prop);
  return origins.some((sym) => {
    if (file.isDefaultLibrarySymbol(sym) && sym.declarations.some((decl) => decl.kind !== MappedType)) return true;
    return sym.declarations.some((decl) =>
      decl.kind === PropertyDeclaration || decl.kind === Parameter || decl.kind === GetAccessor || decl.kind === SetAccessor,
    );
  });
}

function isPrototypeMethodSymbol(prop: TsrsSymbol, native: NativeTypes): boolean {
  const { ast, sync } = native;
  const { MethodDeclaration, MethodSignature } = ast.SyntaxKind;
  if (prop.declarations.length === 0) return (prop.flags & sync.SymbolFlags.Method) !== 0;
  return prop.declarations.some((decl) => {
    if (decl.kind === MethodSignature) return true;
    if (decl.kind !== MethodDeclaration) return false;
    const resolved = declarationNode(native, decl);
    return resolved?.parent === undefined || !ast.isObjectLiteralExpression(resolved.parent);
  });
}

function needsEvalOrderBinding(node: ESTree.BinaryExpression, source: SourceCode): boolean {
  return mayHaveSideEffects(node.left, source) ||
    mayHaveSideEffects(node.right, source) ||
    hasLineComment(node.left, source) ||
    hasLineComment(node.right, source);
}

function mayHaveSideEffects(root: Node, source: SourceCode): boolean {
  let found = false;
  const visit = (node: Node): boolean => {
    if (found || isFunction(node) || (node.type.startsWith("TS") && !isErasedExpression(node))) return false;
    if (node.type === "CallExpression" && isPureGlobalConverter(node.callee, source)) {
      return node.arguments.some(visit);
    }
    if (SIDE_EFFECT_NODE_TYPES.has(node.type) || (node.type === "UnaryExpression" && node.operator === "delete")) {
      found = true;
      return true;
    }
    return forEachAstChild(node, source.visitorKeys, visit);
  };
  visit(root);
  return found;
}

function isPureGlobalConverter(callee: Node, source: SourceCode): boolean {
  const value = unwrapChain(callee);
  if (value.type === "Identifier") {
    return PURE_CONVERTERS.has(value.name) && isUnshadowedGlobalMember(value, value.name, source);
  }
  if (value.type !== "MemberExpression") return false;
  const name = getPropertyName(value);
  return name !== null && PURE_CONVERTERS.has(name) && isUnshadowedGlobalMember(value, name, source);
}

function hasLineComment(part: Node, source: SourceCode): boolean {
  return source.getCommentsInside(part).some((comment) => comment.type === "Line");
}

function hasOwnCallee(node: Node, source: SourceCode): string {
  const variable = findVariable(source.getScope(node), "Object");
  return variable !== null && variable.defs.length > 0 ? "globalThis.Object.hasOwn" : "Object.hasOwn";
}

function formatOperand(part: Node, source: SourceCode): string {
  const text = normalizeCode(source.getText(part));
  return unwrapExpression(part).type === "SequenceExpression" ? `(${text})` : text;
}

function normalizeCode(text: string): string {
  return text.replaceAll(/\s+/gu, " ");
}

export default defineRule({
  meta: {
    type: "problem",
    docs: {
      description: "Use Object.hasOwn instead of the in operator when checking a dynamic string key on a plain object.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      inherited:
        "`{{expr}}` also returns `true` for keys inherited from `Object.prototype` such as \"constructor\" and \"toString\". Use `{{hasOwn}}({{table}}, {{key}})` instead, or store the entries in a `Map` or `Set`.",
      inheritedEvalOrder:
        "`{{expr}}` also returns `true` for keys inherited from `Object.prototype` such as \"constructor\" and \"toString\". Bind the key and table to local constants in order first, then call `{{hasOwn}}(table, key)`, or store the entries in a `Map` or `Set`.",
    },
  },
  createOnce(context) {
    let checks: ESTree.BinaryExpression[] = [];
    let deletions: DeletionSite[] = [];
    let memberWrites: ESTree.AssignmentExpression[] = [];
    return {
      before() {
        const path = { filename: context.filename, cwd: context.cwd };
        checks = [];
        deletions = [];
        memberWrites = [];
        return !isTestFile(path) && !isStoryFile(path) && !isScriptFile(path) && !isGeneratedFile(path, context.sourceCode.text);
      },
      BinaryExpression(node) {
        if (node.operator === "in") checks.push(node);
      },
      UnaryExpression(node) {
        if (node.operator !== "delete") return;
        const arg = unwrapChain(node.argument);
        if (arg.type === "MemberExpression") deletions.push({ node, target: arg.object });
      },
      CallExpression(node) {
        const callee = unwrapChain(node.callee);
        const first = node.arguments[0];
        if (
          callee.type === "MemberExpression" &&
          getPropertyName(callee) === "deleteProperty" &&
          first !== undefined &&
          first.type !== "SpreadElement" &&
          isUnshadowedGlobalMember(callee.object, "Reflect", context.sourceCode)
        ) {
          deletions.push({ node, target: first });
        }
      },
      AssignmentExpression(node) {
        if (node.left.type === "MemberExpression") memberWrites.push(node);
      },
      "Program:exit"() {
        if (checks.length === 0) return;
        const source = context.sourceCode;
        const mutations: MutationTrackers = { deletions, memberWrites };
        const candidates = checks.filter((node) => isCandidate(node, mutations, source));
        if (candidates.length === 0) return;
        const found = tsrsServices(context)?.run((file) => findInheritedChecks(candidates, source, nativeTypes(file))) ?? [];
        for (const node of found) {
          const expr = normalizeCode(source.getText(node));
          const hasOwn = hasOwnCallee(node, source);
          if (needsEvalOrderBinding(node, source)) {
            context.report({ node, messageId: "inheritedEvalOrder", data: { expr, hasOwn } });
          } else {
            const table = formatOperand(node.right, source);
            const key = formatOperand(node.left, source);
            context.report({ node, messageId: "inherited", data: { expr, hasOwn, table, key } });
          }
        }
      },
    };
  },
});
