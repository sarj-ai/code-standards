/**
 * @fileoverview no-inherited-table-handler — keep a lookup by an open string from running a function of `Object.prototype`.
 *
 * Syntax drops the reads that do not use the value as a function, reads on provably null-prototype tables, and those whose
 * key is positively checked or comes from a collection of the program. Types then tell whether the key includes open string
 * and the value a function.
 */

import type { Type } from "tsrs/sync";

import { defineRule, type ESTree, type Identifier, type Node, type SourceCode, tsVariable } from "../types.js";
import { contains, isErasedExpression, isFunction, isNullish, outerExpression, parentOf, unconditionallyTerminates, unwrapChain, unwrapExpression } from "../utils/ast.js";
import { type NativeTypes, nativeTypes, unionMembers } from "../utils/checked-native-source.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isScriptFile, isStoryFile, isTestFile } from "../utils/paths.js";
import { enclosingFunction, localValue, stableValueBinding } from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName, isUnshadowedGlobal, staticValue } from "../utils/static-string.js";
import { tsrsServices } from "../utils/tsrs-services.js";

const NAME = "no-inherited-table-handler";
/** Calls that only compare or test their argument. */
const COMPARING_CALL = /^Boolean$|\.(?:has|includes|indexOf)$/u;
/** Names of objects that hold what a caller sent, such as `body`, `ctx.body` and `toolInput`. */
const REQUEST_DATA = /(?:args|body|input|params|payload|query|req|request)\b/iu;
/** Methods that give their callback the entries of a collection. */
const ENTRY_METHOD = /^(?:every|filter|find|findLast|flatMap|forEach|map|reduce|some)$/u;
const REGEX_METHOD = /^(?:exec|match|matchAll|search|test)$/u;
const MUTATOR_METHOD = /^(?:add|delete|push|set|unshift)$/u;
const MEMBERSHIP_METHOD = /^(?:has|includes|indexOf)$/u;
const PRIMITIVE_CONVERTER = /^(?:BigInt|Boolean|Number|String|Symbol)$/u;
const OWN_KEYS_METHOD = /^(?:entries|getOwnPropertyNames|keys)$/u;
const PRESERVING_KEY_METHOD = /^(?:filter|reverse|slice|sort|toReversed|toSorted)$/u;
const NULL_PROTO_WRAPPER = /^(?:assign|defineProperties|defineProperty|freeze|preventExtensions|seal)$/u;
const FLIP_OP: ReadonlyMap<string, string> = new Map([["<", ">"], ["<=", ">="], [">", "<"], [">=", "<="]]);

type BooleanPolarity = "true" | "false";
type Polarity = BooleanPolarity | "index" | "typeof";
type OwnCheckMethod = "apply" | "call" | "hasOwn" | "hasOwnProperty";
type MessageId = "inherited" | "inheritedComplex" | "inheritedComplexOptional" | "inheritedOptional";
type BinaryNode = Extract<Node, { type: "BinaryExpression" }>;

interface CallInfo {
  readonly polarity: Polarity;
  readonly isMembership: boolean;
  readonly isOptional: boolean;
}

interface ReachContext {
  readonly target: readonly [Node, Node];
  readonly source: SourceCode;
  readonly isMembership: boolean;
  readonly isOptional: boolean;
  readonly seen: Set<Node>;
}

function handlerUses(node: Node, source: SourceCode, seen = new Set<Node>()): readonly Node[] {
  const value = outerExpression(node);
  const parent = parentOf(value);
  switch (parent?.type) {
    case "CallExpression":
      return COMPARING_CALL.test(source.getText(parent.callee)) ? [] : [value];
    case "ArrowFunctionExpression":
    case "JSXExpressionContainer":
    case "Property":
    case "ReturnStatement":
      return [value];
    case "MemberExpression":
      return /^(?:apply|bind|call)$/u.test(getPropertyName(parent) ?? "") ? [value] : [];
    case "AwaitExpression":
    case "ChainExpression":
      return handlerUses(parent, source, seen);
    case "LogicalExpression":
      return parent.operator === "&&" && parent.left === value ? [] : handlerUses(parent, source, seen);
    case "ConditionalExpression":
      return parent.test === value ? [] : handlerUses(parent, source, seen);
    case "VariableDeclarator":
      // `const { length } = TABLE[key]` holds a field of the value.
      if (parent.id.type !== "Identifier") return [];
      return referencesTo(parent, seen, source).flatMap((read) => handlerUses(read, source, seen));
    default:
      return [];
  }
}

function referencesTo(declarator: ESTree.VariableDeclarator, seen: Set<Node>, source: SourceCode): readonly Node[] {
  // `var handler = handler || TABLE[key]` reads itself.
  if (seen.has(declarator)) return [];
  seen.add(declarator);
  return source.getDeclaredVariables(declarator).flatMap(({ references }) => references.map(({ identifier }) => identifier));
}

function isKeyChecked(
  read: ESTree.MemberExpression,
  readOwner: ESTree.Function | ESTree.ArrowFunctionExpression | null,
  uses: readonly Node[],
  calls: readonly ESTree.CallExpression[],
  source: SourceCode,
): boolean {
  const key = source.getText(unwrapExpression(read.property));
  const table = source.getText(unwrapExpression(read.object));
  return uses.every((use) => {
    const maxRange = Math.max(read.range[0], use.range[0]);
    return calls.some((call) => {
      if (call.range[1] > maxRange) return false;
      const info = classifyCall(call, key, table, source);
      if (info === null) return false;
      const owner = enclosingFunction(call);
      if (owner === null || (owner !== readOwner && !contains(owner, read))) return false;
      const ctx: ReachContext = {
        target: [read, use],
        source,
        isMembership: info.isMembership,
        isOptional: info.isOptional,
        seen: new Set(),
      };
      return decidesReach(call, info.polarity, ctx);
    });
  });
}

function classifyCall(call: ESTree.CallExpression, key: string, table: string, source: SourceCode): CallInfo | null {
  const callee = unwrapChain(call.callee);
  const isOptional = call.optional || hasOptionalChain(call.callee);
  if (callee.type === "Identifier") {
    if (PRIMITIVE_CONVERTER.test(callee.name) && isUnshadowedGlobal(source, callee)) return null;
    const texts = argumentTexts(call, source);
    // `tokenFor(store, key)` is mostly about something else, so a plain function must take the key first, or the table too.
    const isAboutKey = !texts.includes(table) ? texts[0] === key : texts.includes(key);
    return isAboutKey ? { polarity: "true", isMembership: false, isOptional } : null;
  }
  return callee.type === "MemberExpression" ? memberCallInfo(call, callee, key, table, source, isOptional) : null;
}

function memberCallInfo(
  call: ESTree.CallExpression,
  callee: ESTree.MemberExpression,
  key: string,
  table: string,
  source: SourceCode,
  isOptional: boolean,
): CallInfo | null {
  const method = getPropertyName(callee);
  if (method !== null && (REGEX_METHOD.test(method) || MUTATOR_METHOD.test(method))) return null;
  const receiver = unwrapChain(callee.object);
  if ((method !== null && PRIMITIVE_CONVERTER.test(method) && isGlobalThis(receiver, source)) ||
    (method === "has" && isReflect(receiver, source))) return null;
  if (method === "call" || method === "apply" || method === "hasOwn" || method === "hasOwnProperty") {
    return hasOwnCallInfo(call, method, receiver, key, table, source, isOptional);
  }
  if (!argumentTexts(call, source).includes(key)) return null;
  return {
    polarity: method === "indexOf" ? "index" : "true",
    isMembership: method !== null && MEMBERSHIP_METHOD.test(method),
    isOptional,
  };
}

function isReflect(node: Node, source: SourceCode): boolean {
  if (node.type === "Identifier") return node.name === "Reflect";
  return node.type === "MemberExpression" && getPropertyName(node) === "Reflect" &&
    isGlobalThis(unwrapChain(node.object), source);
}

function isGlobalThis(node: Node, source: SourceCode): boolean {
  return node.type === "Identifier" && node.name === "globalThis" && isUnshadowedGlobal(source, node);
}

function hasOwnCallInfo(
  call: ESTree.CallExpression,
  method: OwnCheckMethod,
  receiver: Node,
  key: string,
  table: string,
  source: SourceCode,
  isOptional: boolean,
): CallInfo | null {
  const texts = argumentTexts(call, source);
  let matches = false;
  switch (method) {
    case "hasOwn":
      matches = texts[0] === table && texts[1] === key;
      break;
    case "hasOwnProperty":
      matches = source.getText(receiver) === table && texts[0] === key;
      break;
    case "call":
      matches = receiver.type === "MemberExpression" && getPropertyName(receiver) === "hasOwnProperty" &&
        texts[0] === table && texts[1] === key;
      break;
    case "apply":
      matches = receiver.type === "MemberExpression" && getPropertyName(receiver) === "hasOwnProperty" &&
        hasOwnApplyMatch(call, texts[0], key, table, source);
      break;
  }
  return matches ? { polarity: "true", isMembership: true, isOptional } : null;
}

function hasOwnApplyMatch(
  call: ESTree.CallExpression,
  targetText: string | undefined,
  key: string,
  table: string,
  source: SourceCode,
): boolean {
  const args = call.arguments[1];
  if (targetText !== table || args === undefined || args.type === "SpreadElement") return false;
  const list = unwrapExpression(args);
  if (list.type !== "ArrayExpression") return false;
  const [element, extra] = list.elements;
  return extra === undefined && element != null && element.type !== "SpreadElement" &&
    source.getText(unwrapExpression(element)) === key;
}

function argumentTexts(call: ESTree.CallExpression, source: SourceCode): readonly string[] {
  return call.arguments.map((argument) => source.getText(unwrapExpression(argument)));
}

function decidesReach(node: Node, polarity: Polarity, ctx: ReachContext): boolean {
  const parent = parentOf(node);
  if (parent === null) return false;
  if (isErasedExpression(parent) || parent.type === "ChainExpression" || parent.type === "AwaitExpression") {
    return decidesReach(parent, polarity, ctx);
  }
  switch (parent.type) {
    case "VariableDeclarator":
      return parent.init === node && parent.id.type === "Identifier" && isStableDeclarator(parent, ctx.source) &&
        referencesTo(parent, ctx.seen, ctx.source).some((variable) => decidesReach(variable, polarity, ctx));
    case "UnaryExpression": {
      const next = unaryPolarity(parent.operator, polarity, ctx.isMembership);
      return next !== null && decidesReach(parent, next, ctx);
    }
    case "CallExpression":
      return (polarity === "true" || polarity === "false") && parent.callee.type === "Identifier" && parent.callee.name === "Boolean" &&
        parent.arguments[0] === node && decidesReach(parent, polarity, ctx);
    case "BinaryExpression": {
      const next = binaryPolarity(parent, node, polarity, ctx);
      return next !== null && decidesReach(parent, next, ctx);
    }
    case "LogicalExpression":
      return (polarity === "true" || polarity === "false") && logicalDecidesReach(parent, node, polarity, ctx);
    case "ConditionalExpression":
      return (polarity === "true" || polarity === "false") && conditionalDecidesReach(parent, node, polarity, ctx);
    case "IfStatement":
      return (polarity === "true" || polarity === "false") && ifDecidesReach(parent, node, polarity, ctx.target);
    default:
      return false;
  }
}

function isStableDeclarator(declarator: ESTree.VariableDeclarator, source: SourceCode): boolean {
  const [only, extra] = source.getDeclaredVariables(declarator);
  return only !== undefined && extra === undefined && stableValueBinding(tsVariable(only));
}

function unaryPolarity(operator: ESTree.UnaryOperator, polarity: Polarity, isMembership: boolean): Polarity | null {
  switch (operator) {
    case "!":
      return polarity === "true" || polarity === "false" ? flipPolarity(polarity) : null;
    case "~":
      return polarity === "index" ? "true" : null;
    case "typeof":
      return !isMembership && polarity === "true" ? "typeof" : null;
    default:
      return null;
  }
}

function binaryPolarity(
  parent: BinaryNode,
  node: Node,
  polarity: Polarity,
  ctx: ReachContext,
): BooleanPolarity | null {
  const isLeft = parent.left === node;
  const other = isLeft ? parent.right : parent.left;
  const otherValue = staticValue(other)?.value;
  if (polarity === "index") return indexPolarity(parent.operator, isLeft, otherValue);
  const equal = parent.operator === "===" || parent.operator === "==";
  if (!equal && parent.operator !== "!==" && parent.operator !== "!=") return null;
  if (polarity === "typeof") return typeofPolarity(otherValue, equal);
  return booleanBinaryPolarity(polarity, equal, other, otherValue, ctx);
}

function typeofPolarity(otherValue: unknown, equal: boolean): BooleanPolarity | null {
  if (typeof otherValue !== "string") return null;
  if (otherValue === "undefined") return equal ? "false" : "true";
  return equal ? "true" : "false";
}

function booleanBinaryPolarity(
  polarity: BooleanPolarity,
  equal: boolean,
  other: Node,
  otherValue: unknown,
  ctx: ReachContext,
): BooleanPolarity | null {
  if (isNullishOrVoid(other, ctx.source)) return ctx.isMembership ? null : (equal ? flipPolarity(polarity) : polarity);
  if (otherValue === false && ctx.isMembership) return ctx.isOptional ? null : (equal ? flipPolarity(polarity) : polarity);
  if (otherValue === true || !ctx.isMembership) return equal ? polarity : flipPolarity(polarity);
  return null;
}

function indexPolarity(operator: BinaryNode["operator"], isLeft: boolean, otherValue: unknown): BooleanPolarity | null {
  if (typeof otherValue !== "number" || !Number.isFinite(otherValue)) return null;
  const op = isLeft ? operator : (FLIP_OP.get(operator) ?? operator);
  if (otherValue === -1) {
    if (op === "===" || op === "==" || op === "<=") return "false";
    return op === "!==" || op === "!=" || op === ">" ? "true" : null;
  }
  if ((op === "<" && otherValue >= 0) || (op === "<=" && otherValue >= -1)) return "false";
  if (otherValue >= 0 && (op === "===" || op === "==" || op === ">=" || op === ">")) return "true";
  return null;
}

function logicalDecidesReach(
  parent: ESTree.LogicalExpression,
  node: Node,
  polarity: BooleanPolarity,
  ctx: ReachContext,
): boolean {
  const matches = (parent.operator === "&&" && polarity === "true") || (parent.operator === "||" && polarity === "false");
  if (!matches) return false;
  const [read, use] = ctx.target;
  if (parent.left === node && (contains(parent.right, read) || contains(parent.right, use))) return true;
  return decidesReach(parent, polarity, ctx);
}

function conditionalDecidesReach(
  parent: ESTree.ConditionalExpression,
  node: Node,
  polarity: BooleanPolarity,
  ctx: ReachContext,
): boolean {
  const [read, use] = ctx.target;
  if (parent.test !== node) {
    const branch = parent.consequent === node ? parent.alternate : parent.consequent;
    const other = staticValue(branch)?.value;
    const falsy = other === false || isNullishOrVoid(branch, ctx.source);
    return ((falsy && polarity === "true") || (other === true && polarity === "false")) &&
      decidesReach(parent, polarity, ctx);
  }
  if (contains(parent.consequent, read) || contains(parent.consequent, use)) return polarity === "true";
  if (contains(parent.alternate, read) || contains(parent.alternate, use)) return polarity === "false";
  const consequent = staticValue(parent.consequent)?.value;
  const alternate = staticValue(parent.alternate)?.value;
  if (consequent === true && alternate === false) return decidesReach(parent, polarity, ctx);
  if (consequent === false && alternate === true) return decidesReach(parent, flipPolarity(polarity), ctx);
  return false;
}

function ifDecidesReach(
  parent: ESTree.IfStatement,
  node: Node,
  polarity: BooleanPolarity,
  target: readonly [Node, Node],
): boolean {
  if (parent.test !== node) return false;
  const [read, use] = target;
  if (contains(parent.consequent, read) || contains(parent.consequent, use)) return polarity === "true";
  if (parent.alternate !== null && (contains(parent.alternate, read) || contains(parent.alternate, use))) return polarity === "false";
  if (parent.range[1] > Math.max(read.range[0], use.range[0]) || !dominatesFallthrough(parent, target)) return false;
  return (polarity === "false" && unconditionallyTerminates(parent.consequent)) ||
    (polarity === "true" && parent.alternate !== null && unconditionallyTerminates(parent.alternate));
}

function dominatesFallthrough(statement: ESTree.IfStatement, [read, use]: readonly [Node, Node]): boolean {
  let current: Node = statement;
  while (true) {
    const parent = parentOf(current);
    if (parent === null) return false;
    if (parent.type === "IfStatement") {
      if (!otherBranchTerminates(parent, current)) return false;
      current = parent;
      continue;
    }
    if (contains(parent, read) || contains(parent, use)) return true;
    const outer = parent.type === "BlockStatement" ? parentOf(parent) : null;
    if (outer?.type === "IfStatement" && otherBranchTerminates(outer, parent)) {
      current = outer;
      continue;
    }
    return false;
  }
}

function otherBranchTerminates(statement: ESTree.IfStatement, branch: Node): boolean {
  if (statement.alternate === branch) return unconditionallyTerminates(statement.consequent);
  return statement.consequent === branch && statement.alternate !== null && unconditionallyTerminates(statement.alternate);
}

function isNullishOrVoid(node: Node, source: SourceCode, seen = new Set<Node>()): boolean {
  const value = unwrapExpression(node);
  if (isNullish(value) || (value.type === "UnaryExpression" && value.operator === "void")) return true;
  if (value.type !== "Identifier" || seen.has(value)) return false;
  seen.add(value);
  const initial = localValue(source, value);
  return initial !== null && isNullishOrVoid(initial, source, seen);
}

function flipPolarity(polarity: BooleanPolarity): BooleanPolarity {
  return polarity === "true" ? "false" : "true";
}

function isWrittenBefore(read: ESTree.MemberExpression, reads: readonly ESTree.MemberExpression[], source: SourceCode): boolean {
  return reads.some((write) => write.parent.type === "AssignmentExpression" && write.parent.operator === "=" &&
    write.parent.left === write && write.range[0] < read.range[0] &&
    contains(enclosingFunction(write) ?? write, read) && source.getText(write) === source.getText(read));
}

function isOwnKey(read: ESTree.MemberExpression, source: SourceCode): boolean {
  const name = unwrapChain(read.property);
  const value = unwrapChain(name.type === "Identifier" ? localValue(source, name) ?? name : name);
  // The type of `${kind}:${id}` is only a template between the brackets, not in a variable.
  if (value.type === "TemplateLiteral") return value.quasis.some((quasi) => quasi.value.raw !== "");
  if ((value.type === "Identifier" ? value.name : getPropertyName(value)) === "pathname") return true;
  const origin = value.type === "Identifier" ? collectionOf(value, source) : null;
  if (origin === null) return false;
  const table = source.getText(unwrapExpression(read.object));
  return isOwnKeysOfTable(origin, table, source) || !REQUEST_DATA.test(source.getText(origin));
}

function collectionOf(key: Identifier, source: SourceCode): Node | null {
  const definition = findVariable(source.getScope(key), key.name)?.defs[0]?.node;
  if (definition?.type === "VariableDeclarator") {
    const loop = parentOf(definition.parent);
    return loop?.type === "ForOfStatement" || loop?.type === "ForInStatement" ? loop.right : null;
  }
  const call = definition !== undefined && isFunction(definition) ? parentOf(definition) : null;
  const callee = call?.type === "CallExpression" ? call.callee : null;
  return callee?.type === "MemberExpression" && ENTRY_METHOD.test(getPropertyName(callee) ?? "") ? callee.object : null;
}

function isOwnKeysOfTable(origin: Node, table: string, source: SourceCode): boolean {
  const seen = new Set<Node>();
  let current = unwrapChain(origin);
  while (true) {
    if (current.type === "Identifier") {
      const next = followLocal(current, source, seen);
      if (next === null) return false;
      current = next;
      continue;
    }
    if (current.type !== "CallExpression") return false;
    const callee = unwrapChain(current.callee);
    if (callee.type !== "MemberExpression") return false;
    const method = getPropertyName(callee);
    if (isObjectOwnKeysCall(current, callee, method, table, source)) return true;
    if (method === null || !PRESERVING_KEY_METHOD.test(method)) return false;
    current = unwrapChain(callee.object);
  }
}

function followLocal(node: Identifier, source: SourceCode, seen: Set<Node>): Node | null {
  if (seen.has(node)) return null;
  seen.add(node);
  const initial = localValue(source, node);
  return initial === null ? null : unwrapChain(initial);
}

function isObjectOwnKeysCall(
  call: ESTree.CallExpression,
  callee: ESTree.MemberExpression,
  method: string | null,
  table: string,
  source: SourceCode,
): boolean {
  const receiver = unwrapExpression(callee.object);
  const first = call.arguments[0];
  return receiver.type === "Identifier" && receiver.name === "Object" && isUnshadowedGlobal(source, receiver) &&
    method !== null && OWN_KEYS_METHOD.test(method) &&
    first !== undefined && first.type !== "SpreadElement" && source.getText(unwrapExpression(first)) === table;
}

function isNullPrototypeTable(node: Node, source: SourceCode, seen = new Set<Node>()): boolean {
  const value = unwrapChain(node);
  if (seen.has(value)) return false;
  seen.add(value);
  if (value.type === "Identifier") {
    const initial = localValue(source, value);
    return initial !== null && isNullPrototypeTable(initial, source, seen);
  }
  if (value.type === "ObjectExpression") {
    // Only non-computed, non-shorthand `__proto__: null` sets a null prototype; `["__proto__"]: null` and `{ __proto__ }` define an own property.
    return value.properties.some((property) =>
      property.type === "Property" && !property.computed && property.kind === "init" && !property.shorthand &&
      ((property.key.type === "Identifier" && property.key.name === "__proto__") ||
        (property.key.type === "Literal" && property.key.value === "__proto__")) &&
      isNullLiteral(property.value, source),
    );
  }
  if (value.type !== "CallExpression" || value.arguments.length === 0) return false;
  const callee = unwrapChain(value.callee);
  if (callee.type !== "MemberExpression") return false;
  const receiver = unwrapExpression(callee.object);
  if (receiver.type !== "Identifier" || receiver.name !== "Object" || !isUnshadowedGlobal(source, receiver)) return false;
  const method = getPropertyName(callee);
  const first = value.arguments[0];
  if (first === undefined || first.type === "SpreadElement") return false;
  if (method === "create") return isNullLiteral(first, source);
  return method !== null && NULL_PROTO_WRAPPER.test(method) && isNullPrototypeTable(first, source, seen);
}

function isNullLiteral(node: Node, source: SourceCode, seen = new Set<Node>()): boolean {
  const value = unwrapExpression(node);
  if (value.type === "Literal") return value.raw === "null";
  if (value.type !== "Identifier" || seen.has(value)) return false;
  seen.add(value);
  const initial = localValue(source, value);
  return initial !== null && isNullLiteral(initial, source, seen);
}

function messageIdFor(node: ESTree.MemberExpression): MessageId {
  if (node.optional || hasOptionalChain(node.object)) {
    return node.object.type === "Identifier" ? "inheritedOptional" : "inheritedComplexOptional";
  }
  return isSimpleTableExpression(node.object) ? "inherited" : "inheritedComplex";
}

function isSimpleTableExpression(node: Node): boolean {
  let current = node;
  while (current.type === "MemberExpression" && !current.optional) {
    if (current.computed && current.property.type !== "Identifier" && current.property.type !== "Literal") return false;
    current = current.object;
  }
  return current.type === "Identifier" || current.type === "ThisExpression";
}

function hasOptionalChain(node: Node): boolean {
  let current = unwrapExpression(node);
  while (true) {
    if (current.type === "ChainExpression") return true;
    if (current.type === "MemberExpression") {
      if (current.optional) return true;
      current = unwrapExpression(current.object);
    } else if (current.type === "CallExpression") {
      if (current.optional) return true;
      current = unwrapExpression(current.callee);
    } else {
      return false;
    }
  }
}

function findsInheritedFunction(read: ESTree.MemberExpression, native: NativeTypes): boolean {
  const { checker, sync } = native;
  const [key, value] = [read.property, read].map((node) => native.outerNode(node));
  return key !== undefined && value !== undefined &&
    hasOpenString(checker.getTypeAtLocation(key), native) &&
    unionMembers(checker.getTypeAtLocation(value)).some((type) => checker.getSignaturesOfType(type, sync.SignatureKind.Call).length > 0);
}

function hasOpenString(type: Type, native: NativeTypes): boolean {
  const { checker, sync } = native;
  if (type.flags === sync.TypeFlags.String) return true;
  if (type.isUnionType()) return type.getTypes().some((member) => hasOpenString(member, native));
  if (!type.isIntersectionType()) return false;
  const parts = type.getTypes();
  return parts.some((part) => part.flags === sync.TypeFlags.String) &&
    parts.every((part) => part.flags === sync.TypeFlags.String ||
      ((part.flags & sync.TypeFlags.Object) !== 0 && checker.getPropertiesOfType(part).length === 0 &&
        checker.getIndexInfosOfType(part).length === 0));
}

export default defineRule({
  meta: {
    type: "problem",
    docs: { description: "Do not run a handler that an open string finds in a plain object without an own-key check.", url: docsUrl(NAME) },
    schema: [],
    messages: {
      inherited:
        "`{{read}}` also finds the functions that every object inherits: for the key \"constructor\" or \"toString\" it is not `undefined`, and the wrong function runs instead of the answer for an unknown key. " +
        "Read it with `Object.hasOwn({{table}}, {{key}}) ? {{read}} : undefined`. Or make the table a `Map`, then replace `Object.keys({{table}})` by `[...{{table}}.keys()]`.",
      inheritedComplex:
        "`{{read}}` also finds the functions that every object inherits: for the key \"constructor\" or \"toString\" it is not `undefined`, and the wrong function runs instead of the answer for an unknown key. " +
        "Bind the table to a local constant `table` and read it with `Object.hasOwn(table, {{key}}) ? table[{{key}}] : undefined`. Or make it a `Map`, then replace `Object.keys(table)` by `[...table.keys()]`.",
      inheritedOptional:
        "`{{read}}` also finds the functions that every object inherits: for the key \"constructor\" or \"toString\" it is not `undefined`, and the wrong function runs instead of the answer for an unknown key. " +
        "Read it with `{{table}} != null && Object.hasOwn({{table}}, {{key}}) ? {{table}}[{{key}}] : undefined`. Or make the table a `Map` and read it with `{{table}}?.get({{key}})`.",
      inheritedComplexOptional:
        "`{{read}}` also finds the functions that every object inherits: for the key \"constructor\" or \"toString\" it is not `undefined`, and the wrong function runs instead of the answer for an unknown key. " +
        "Bind the table to a local constant `table` and read it with `table != null && Object.hasOwn(table, {{key}}) ? table[{{key}}] : undefined`. Or make it a `Map` and read it with `table?.get({{key}})`.",
    },
  },
  createOnce(context) {
    let reads: ESTree.MemberExpression[] = [];
    let calls: ESTree.CallExpression[] = [];
    return {
      before() {
        const path = { filename: context.filename, cwd: context.cwd };
        reads = [];
        calls = [];
        return !isTestFile(path) && !isStoryFile(path) && !isScriptFile(path) && !isGeneratedFile(path, context.sourceCode.text);
      },
      CallExpression(node) {
        calls.push(node);
      },
      MemberExpression(node) {
        // The first two conditions only save requests for types. At module level the key comes from the program, not from a request.
        if (node.computed && node.property.type !== "Literal" && enclosingFunction(node) !== null) reads.push(node);
      },
      "Program:exit"() {
        const source = context.sourceCode;
        const candidates = reads.filter((read) => {
          const uses = handlerUses(read, source);
          if (uses.length === 0 || isNullPrototypeTable(read.object, source) || isOwnKey(read, source) || isWrittenBefore(read, reads, source)) {
            return false;
          }
          return !isKeyChecked(read, enclosingFunction(read), uses, calls, source);
        });
        if (candidates.length === 0) return;
        const found = tsrsServices(context)?.run((file) => candidates.filter((read) => findsInheritedFunction(read, nativeTypes(file)))) ?? [];
        for (const node of found) {
          const [read, table, key] = [node, node.object, node.property].map((part) => source.getText(part).replaceAll(/\s+/gu, " "));
          const messageId = messageIdFor(node);
          const data = messageId === "inheritedComplex" || messageId === "inheritedComplexOptional" ? { read, key } : { read, table, key };
          context.report({ node, messageId, data });
        }
      },
    };
  },
});
