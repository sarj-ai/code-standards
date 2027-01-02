/**
 * @fileoverview prefer-schema-for-api-payload — require runtime validation of external JSON fields and typed HTTP results.
 *
 * Port of the 18.x `prefer-schema-for-api-payload` rule. Same
 * algorithm; the test/script/generated file gate and per-file state reset run
 * in `before()`. Parent walks use `parentOf()` because Oxlint's
 * `Program.parent` is `null`.
 *
 * Examples: https://github.com/sarj-ai/code-standards/blob/main/packages/typescript/tests/rules/prefer-schema-for-api-payload.test.ts
 */

import { defineRule, type Context, type ESTree, type Node, type Scope, type SourceCode, type TsReference, type TsVariable } from "../types.js";
import { tsVariable } from "../types.js";
import { forEachAstChild, forEachOwnAstChild, isErasedExpression, isFunction, outerExpression, parentOf, unconditionallyTerminates } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { importSpecifierName } from "../utils/import-specifier-name.js";
import { nativeFetchReference } from "../utils/native-fetch-reference.js";
import { isGeneratedFile, isScriptFile, isTestFile } from "../utils/paths.js";
import { enclosingFunction, stableFunctionDeclaration, writtenMember } from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName } from "../utils/static-string.js";
import { typeBinding } from "../utils/type-binding.js";
import { isHonoContext } from "./_http-hono-bindings.js";

const NAME = "prefer-schema-for-api-payload";

type Identifier = Extract<Node, { type: "Identifier" }>;
type IsKnownLocalText = (candidate: Node | null | undefined) => boolean;
type RawPayloadKind = "response-json" | "json-parse";

/** Peel TypeScript wrappers and optional chains, which do not affect the underlying value. */
const unwrap = (node: Node | null | undefined): Node | null => {
  let current = node ?? null;
  while (current !== null && (isErasedExpression(current) || current.type === "ChainExpression")) current = current.expression;
  return current;
};

/** Promise methods that preserve an unvalidated payload. */
const PROMISE_CHAIN_METHODS: ReadonlySet<string> = new Set(["then", "catch", "finally"]);

/** The value or promise before `await` and steps that keep its payload. */
function beforePassthrough(
  node: Node | null | undefined,
  context: Context,
  options: { readonly conditionals: boolean },
): Node | null {
  const current = unwrap(node);
  if (current === null) return null;
  if (current.type === "AwaitExpression") return beforePassthrough(current.argument, context, options);
  const fallbackBranch = unwrapFallbackBranch(current, context, options);
  if (fallbackBranch !== null) return beforePassthrough(fallbackBranch, context, options);
  const callee = current.type === "CallExpression" ? unwrap(current.callee) : null;
  if (current.type !== "CallExpression" || callee?.type !== "MemberExpression") return current;
  const method = getPropertyName(callee);
  const keepsPayload = method === "then" ? preservesFulfilledPayload(current.arguments[0], context) : method === "catch" || method === "finally";
  return keepsPayload ? beforePassthrough(callee.object, context, options) : current;
}

function unwrapFallbackBranch(
  current: Node,
  context: Context,
  options: { readonly conditionals: boolean },
): Node | null {
  if (current.type === "LogicalExpression" && (current.operator === "??" || current.operator === "||")) {
    const right = unwrap(current.right);
    return right !== null && isEmptyResult(right, context) ? current.left : null;
  }
  if (!options.conditionals || current.type !== "ConditionalExpression") return null;
  const alternate = unwrap(current.alternate);
  if (alternate !== null && isEmptyResult(alternate, context)) return current.consequent;
  const consequent = unwrap(current.consequent);
  return consequent !== null && isEmptyResult(consequent, context) ? current.alternate : null;
}

/** Match optionally awaited `.json()` calls and non-local `JSON.parse()` calls. */
const rawPayloadKind = (
  node: Node | null | undefined,
  context: Context,
  isKnownLocalText: IsKnownLocalText,
  responseUse: ResponseUse,
): RawPayloadKind | null => {
  const current = beforePassthrough(node, context, { conditionals: true });
  if (current?.type !== "CallExpression") return null;
  const callee = unwrap(current.callee);
  if (callee?.type !== "MemberExpression") return null;
  const property = getPropertyName(callee);
  if (property === "json") {
    return current.arguments.length === 0 && isResponseSource(callee.object, context, responseUse)
      ? "response-json"
      : null;
  }
  if (property === "then") {
    return responseUse === "field-access" && isResponseSource(callee.object, context, "field-access") &&
      returnsRawJson(current.arguments[0], context, isKnownLocalText) ? "response-json" : null;
  }
  // Other `.parse()` calls may be the requested schema validation.
  return property === "parse" && isJsonParseOfPeerText(current, callee.object, context, isKnownLocalText)
    ? "json-parse"
    : null;
};

const isRawPayloadSource = (
  node: Node | null | undefined,
  context: Context,
  isKnownLocalText: IsKnownLocalText,
): boolean => rawPayloadKind(node, context, isKnownLocalText, "field-access") !== null;

/** Prove passthrough without guessing what an opaque fulfillment callback returns. */
const preservesFulfilledPayload = (node: Node | null | undefined, context: Context): boolean => {
  const callback = unwrap(node);
  if (callback === null || callback.type === "Literal" && callback.value === null) return true;
  if (callback.type === "Identifier") return callback.name === "undefined" && isUnshadowedGlobal(callback, context);
  if (callback.type !== "ArrowFunctionExpression" || callback.async || callback.params.length !== 1) return false;
  const parameter = callback.params[0] as Node | undefined;
  let returned = unwrap(callback.body);
  if (returned?.type === "BlockStatement") {
    const [statement] = returned.body;
    returned = returned.body.length === 1 && statement?.type === "ReturnStatement" ? unwrap(statement.argument) : null;
  }
  if (parameter?.type !== "Identifier" || returned?.type !== "Identifier") return false;
  const binding = findVariable(context.sourceCode.getScope(parameter), parameter.name);
  return binding !== null && findVariable(context.sourceCode.getScope(returned), returned.name) === binding;
};

/** An inline callback whose every return is a raw `response.json()`, or no payload for a failed response. */
const returnsRawJson = (node: Node | null | undefined, context: Context, isKnownLocalText: IsKnownLocalText): boolean => {
  const callback = unwrap(node);
  if (callback === null || !isFunction(callback) || callback.generator || callback.body === null) return false;
  const { visitorKeys } = context.sourceCode;
  // A cast that the callback returns has its own report; the payload behind it needs no second one.
  const isReported = (child: Node): boolean =>
    child.type === "CallExpression" &&
    (returnsAssertedResponseJson(child, context) || directReturnCastKind(child, context, isKnownLocalText) !== null) ||
    forEachAstChild(child, visitorKeys, isReported);
  let readsJson = false;
  const isOpaque = (returned: Node | null): boolean => {
    const value = unwrap(returned);
    if (value === null || isEmptyResult(value, context)) return false;
    if (value.type === "ConditionalExpression") return isOpaque(value.consequent) || isOpaque(value.alternate);
    readsJson = true;
    return rawPayloadKind(value, context, isKnownLocalText, "field-access") !== "response-json" || isReported(value);
  };
  const hasOpaqueReturn = (child: Node): boolean =>
    child.type === "ReturnStatement"
      ? isOpaque(child.argument)
      : !isFunction(child) && forEachAstChild(child, visitorKeys, hasOpaqueReturn);
  const { body } = callback;
  return !(body.type === "BlockStatement" ? hasOpaqueReturn(body) : isOpaque(body)) && readsJson;
};

/** Null, undefined, an empty literal or `Promise.reject(...)`: nothing a handler could read unvalidated. */
const isEmptyResult = (value: Node, context: Context): boolean => {
  if (value.type === "ObjectExpression") return value.properties.length === 0;
  if (value.type === "ArrayExpression") return value.elements.length === 0;
  const callee = value.type === "CallExpression" ? value.callee : null;
  return isNullishLiteral(value, context) ||
    callee?.type === "MemberExpression" && getPropertyName(callee) === "reject" &&
    callee.object.type === "Identifier" && callee.object.name === "Promise" && isUnshadowedGlobal(callee.object, context);
};

/** `JSON.parse(text)` where `text` is neither `JSON.stringify(...)` nor repository-local file text. */
const isJsonParseOfPeerText = (
  call: ESTree.CallExpression,
  receiver: Node,
  context: Context,
  isKnownLocalText: IsKnownLocalText,
): boolean => {
  const object = unwrap(receiver);
  const [text] = call.arguments;
  return object?.type === "Identifier" && object.name === "JSON" && isUnshadowedGlobal(object, context) &&
    !isJsonStringifyCall(unwrap(text), context) && !isLocalFileRead(text) && !isKnownLocalText(text);
};

const isJsonStringifyCall = (node: Node | null, context: Context): boolean =>
  node?.type === "CallExpression" &&
  node.arguments.length === 1 &&
  node.callee.type === "MemberExpression" &&
  node.callee.object.type === "Identifier" &&
  node.callee.object.name === "JSON" &&
  getPropertyName(node.callee) === "stringify" &&
  isUnshadowedGlobal(node.callee.object, context);

const isUnshadowedGlobal = (identifier: Identifier, context: Context): boolean =>
  (findVariable(context.sourceCode.getScope(identifier), identifier.name)?.defs.length ?? 0) === 0;

const NEXT_SERVER_MODULE = "next/server";
const MAX_TYPE_DEPTH = 8;
const RESPONSE_GLOBALS: ReadonlySet<string> = new Set(["Request", "Response"]);

const isResponseGlobal = (node: Node, context: Context): boolean =>
  node.type === "Identifier" && RESPONSE_GLOBALS.has(node.name) && isUnshadowedGlobal(node, context);

type ResponseUse = "field-access" | "typed-return" | "wrapper";

const isResponseSource = (node: Node, context: Context, use: ResponseUse, seen = new Set<Node>()): boolean => {
  let current = unwrap(node);
  if (current?.type === "AwaitExpression") current = unwrap(current.argument);
  if (current === null || seen.has(current)) return false;
  seen.add(current);
  try {
    if (current.type === "CallExpression") {
      const callee = unwrap(current.callee);
      if (
        current.arguments.length === 0 &&
        callee?.type === "MemberExpression" &&
        getPropertyName(callee) === "clone" &&
        isResponseSource(callee.object, context, use, seen)
      ) {
        return true;
      }
      return nativeFetchReference(current.callee, context.sourceCode) ||
        use === "typed-return" && isLocalResponseWrapper(current.callee, context);
    }
    if (current.type === "NewExpression") {
      return use === "field-access" && (
        isResponseGlobal(current.callee, context) ||
        isNextRequestValueCallee(unwrap(current.callee), context.sourceCode)
      );
    }
    if (current.type === "MemberExpression") return use === "field-access" && isHonoRequest(current, context);
    return current.type === "Identifier" && isResponseBinding(current, context, use, seen);
  } finally {
    seen.delete(current);
  }
};

function isNextRequestValueCallee(callee: Node | null, source: SourceCode): boolean {
  if (callee === null) return false;
  if (callee.type === "Identifier") {
    const binding = valueBinding(source, callee);
    return binding !== null && isNextServerImport(binding, "value-named");
  }
  if (callee.type !== "MemberExpression" || callee.optional || getPropertyName(callee) !== "NextRequest") {
    return false;
  }
  const object = unwrap(callee.object);
  if (object?.type !== "Identifier") return false;
  const binding = valueBinding(source, object);
  return binding !== null && isNextServerImport(binding, "value-namespace");
}

function valueBinding(source: SourceCode, identifier: Identifier): TsVariable | null {
  for (let scope: Scope | null = source.getScope(identifier); scope !== null; scope = scope.upper) {
    const entry = scope.set.get(identifier.name);
    if (entry === undefined) continue;
    const variable = tsVariable(entry);
    if (variable.isValueVariable) return variable;
  }
  return null;
}

const isHonoRequest = (node: ESTree.MemberExpression, context: Context): boolean => {
  const object = unwrap(node.object);
  if (getPropertyName(node) !== "req" || object?.type !== "Identifier") return false;
  const binding = findVariable(context.sourceCode.getScope(object), object.name);
  return binding !== null && isHonoContext(binding, context.sourceCode);
};

/** Follow a stable binding, requiring fetch provenance inside wrappers. */
const isResponseBinding = (identifier: Identifier, context: Context, use: ResponseUse, seen: Set<Node>): boolean => {
  const binding = findVariable(context.sourceCode.getScope(identifier), identifier.name);
  if (binding?.defs.length !== 1) return false;
  const [definition] = binding.defs;
  if (definition === undefined) return false;
  const writes = binding.references.filter((reference) => reference.isWrite() && reference.init !== true);
  if (writes.length === 0) return isStableResponseBinding(definition, context, use, seen);
  return isReassignedResponseBinding(definition, writes, context, use, seen);
};

function isStableResponseBinding(
  definition: TsVariable["defs"][number],
  context: Context,
  use: ResponseUse,
  seen: Set<Node>,
): boolean {
  if ((use === "field-access" || use === "typed-return" && definition.type === "Parameter") &&
    hasResponseAnnotation(definition.name, context, use === "field-access")) return true;
  if (use === "field-access" && definition.type === "Parameter") {
    const callback = definition.node;
    const promise = isFunction(callback) && callback.params[0] === definition.name ? promiseOfCallback(callback) : null;
    return promise !== null && isResponseSource(promise, context, use, seen);
  }
  if (definition.type !== "Variable") return false;
  const kind = (definition.parent as ESTree.VariableDeclaration | null)?.kind;
  if (kind !== "const" && kind !== "let") return false;
  const declarator = definition.node as ESTree.VariableDeclarator;
  return declarator.init !== null && isResponseSource(declarator.init, context, use, seen);
}

function isReassignedResponseBinding(
  definition: TsVariable["defs"][number],
  writes: readonly TsReference[],
  context: Context,
  use: ResponseUse,
  seen: Set<Node>,
): boolean {
  if (definition.type !== "Variable" || (definition.parent as ESTree.VariableDeclaration | null)?.kind !== "let") {
    return false;
  }
  const declarator = definition.node as ESTree.VariableDeclarator;
  let hasResponse = false;
  if (declarator.init !== null && !isNullishLiteral(declarator.init, context)) {
    if (!isResponseSource(declarator.init, context, use, seen)) return false;
    hasResponse = true;
  }
  for (const write of writes) {
    const rhs = nonInitWriteRhs(write);
    if (rhs === null) return false;
    if (isNullishLiteral(rhs, context)) continue;
    if (!isResponseSource(rhs, context, use, seen)) return false;
    hasResponse = true;
  }
  return hasResponse;
}

function nonInitWriteRhs(reference: TsReference): Node | null {
  const parent = parentOf(reference.identifier);
  return parent?.type === "AssignmentExpression" && parent.operator === "=" && parent.left === reference.identifier
    ? parent.right
    : null;
}

/** The promise whose value an inline `then` callback receives. */
const promiseOfCallback = (callback: Node): Node | null => {
  const call = parentOf(outerExpression(callback));
  const callee = call?.type === "CallExpression" && unwrap(call.arguments[0]) === callback ? unwrap(call.callee) : null;
  return callee?.type === "MemberExpression" && getPropertyName(callee) === "then" ? callee.object : null;
};

/** `name: Request`, `name: Response`, or `name: NextRequest` from `next/server`. */
const hasResponseAnnotation = (name: Node, context: Context, acceptRequest: boolean): boolean => {
  const annotation = name.type === "Identifier" ? name.typeAnnotation?.typeAnnotation : undefined;
  if (annotation === undefined) return false;
  if (
    annotation.type === "TSTypeReference" &&
    annotation.typeName.type === "Identifier" &&
    (acceptRequest || annotation.typeName.name === "Response") &&
    isResponseGlobal(annotation.typeName, context)
  ) {
    return true;
  }
  return acceptRequest && isNextRequestType(annotation, context, new Set());
};

function isNextRequestType(typeNode: Node, context: Context, seen: Set<TsVariable>): boolean {
  if (seen.size >= MAX_TYPE_DEPTH) return false;
  let current = typeNode;
  while (current.type === "TSParenthesizedType") current = current.typeAnnotation;
  if (current.type === "TSIntersectionType") {
    return current.types.some((member) => isNextRequestType(member, context, seen));
  }
  if (current.type === "TSUnionType") {
    return isNextRequestUnion(current.types, context, seen);
  }
  if (current.type !== "TSTypeReference") return false;
  if (current.typeName.type === "TSQualifiedName") {
    return isQualifiedNextRequestType(current.typeName, context.sourceCode);
  }
  if (current.typeName.type !== "Identifier") return false;
  if (current.typeName.name === "Readonly" && current.typeArguments?.params.length === 1) {
    const builtinCheck = typeBinding(context.sourceCode, current.typeName);
    if (builtinCheck !== null && builtinCheck.defs.length > 0) return false;
    const [inner] = current.typeArguments.params;
    return inner !== undefined && isNextRequestType(inner, context, seen);
  }
  if (current.typeArguments != null) return false;
  const resolved = typeBinding(context.sourceCode, current.typeName);
  if (resolved === null) return false;
  if (isNextServerImport(resolved, "type-named")) return true;
  if (seen.has(resolved) || resolved.defs.length !== 1) return false;
  const [definition] = resolved.defs;
  if (definition?.node.type !== "TSTypeAliasDeclaration" || definition.node.typeParameters != null) return false;
  seen.add(resolved);
  const matched = isNextRequestType(definition.node.typeAnnotation, context, seen);
  seen.delete(resolved);
  return matched;
}

function isNextRequestUnion(members: readonly Node[], context: Context, seen: Set<TsVariable>): boolean {
  let hasNextRequest = false;
  for (const member of members) {
    if (isNextRequestType(member, context, seen)) {
      hasNextRequest = true;
      continue;
    }
    if (!isAllowedNextRequestUnionMember(member, context)) return false;
  }
  return hasNextRequest;
}

function isAllowedNextRequestUnionMember(typeNode: Node, context: Context): boolean {
  let current = typeNode;
  while (current.type === "TSParenthesizedType") current = current.typeAnnotation;
  if (current.type === "TSNullKeyword" || current.type === "TSUndefinedKeyword") return true;
  if (
    current.type !== "TSTypeReference" ||
    current.typeName.type !== "Identifier" ||
    current.typeName.name !== "Request" ||
    current.typeArguments != null
  ) {
    return false;
  }
  const binding = typeBinding(context.sourceCode, current.typeName);
  return binding === null || binding.defs.length === 0;
}

function isQualifiedNextRequestType(qualified: ESTree.TSQualifiedName, source: SourceCode): boolean {
  if (qualified.left.type !== "Identifier" || qualified.right.type !== "Identifier" || qualified.right.name !== "NextRequest") {
    return false;
  }
  const resolved = typeBinding(source, qualified.left);
  return resolved !== null && isNextServerImport(resolved, "type-namespace");
}

type NextServerImportKind = "type-named" | "value-named" | "type-namespace" | "value-namespace";
type ImportDefVerdict = "match" | "skip" | "reject";

function isNextServerImport(binding: TsVariable, kind: NextServerImportKind): boolean {
  let matched = false;
  for (const definition of binding.defs) {
    const verdict = classifyNextServerDefinition(definition, kind);
    if (verdict === "reject") return false;
    if (verdict === "match") matched = true;
  }
  return matched;
}

function classifyNextServerDefinition(
  definition: TsVariable["defs"][number],
  kind: NextServerImportKind,
): ImportDefVerdict {
  const valueOnly = kind === "value-named" || kind === "value-namespace";
  const declaration = definition.type === "ImportBinding" ? definition.parent : null;
  const fromNextServer = declaration?.type === "ImportDeclaration" && declaration.source.value === NEXT_SERVER_MODULE;
  if (!fromNextServer || (valueOnly && declaration.importKind === "type")) {
    return !valueOnly || definition.isVariableDefinition ? "reject" : "skip";
  }
  if (kind === "type-namespace" || kind === "value-namespace") {
    return definition.node.type === "ImportNamespaceSpecifier" ? "match" : "reject";
  }
  if (definition.node.type !== "ImportSpecifier") return "reject";
  if (valueOnly && definition.node.importKind === "type") return "skip";
  return importSpecifierName(definition.node) === "NextRequest" ? "match" : "reject";
}

/** Follow one stable local wrapper with a single final return of a native fetch result. */
function isLocalResponseWrapper(callee: Node, context: Context): boolean {
  if (callee.type !== "Identifier") return false;
  const wrapper = stableFunctionDeclaration(context.sourceCode, callee);
  if (wrapper === null || wrapper.generator || wrapper.body?.type !== "BlockStatement") return false;
  const result = wrapper.body.body.at(-1);
  if (result?.type !== "ReturnStatement" || result.argument === null || !isResponseSource(result.argument, context, "wrapper")) return false;
  const { visitorKeys } = context.sourceCode;
  const hasOtherReturn = (node: Node): boolean =>
    node !== result && !isFunction(node) &&
    (node.type === "ReturnStatement" || forEachAstChild(node, visitorKeys, hasOtherReturn));
  return !forEachAstChild(wrapper.body, visitorKeys, hasOtherReturn);
}

/** A generic native body read can claim a contract without proving it. Match direct returns of that claim. */
function returnsAssertedResponseJson(call: ESTree.CallExpression, context: Context): boolean {
  const asserted = call.typeArguments?.params[0];
  if (asserted === undefined || asserted.type === "TSUnknownKeyword" || asserted.type === "TSAnyKeyword" ||
    asserted.type === "TSVoidKeyword" || call.arguments.length !== 0) return false;
  const callee = unwrap(call.callee);
  if (callee?.type !== "MemberExpression" || getPropertyName(callee) !== "json") return false;
  const expression = outerExpression(call);
  const awaited = parentOf(expression);
  const returned = awaited?.type === "AwaitExpression" ? outerExpression(awaited) : expression;
  const parent = parentOf(returned);
  return (parent?.type === "ReturnStatement" || parent?.type === "ArrowFunctionExpression" && parent.body === returned) &&
    isResponseSource(callee.object, context, "typed-return");
}

const OPEN_TYPES: ReadonlySet<string> = new Set(["TSUnknownKeyword", "TSAnyKeyword", "TSVoidKeyword"]);

function isOpenOrConstType(type: ESTree.TSType): boolean {
  return (
    OPEN_TYPES.has(type.type) ||
    (type.type === "TSTypeReference" &&
      type.typeName.type === "Identifier" &&
      type.typeName.name === "const")
  );
}

function isNullishLiteral(node: Node, context: Context): boolean {
  const value = unwrap(node);
  if (value === null) return false;
  if (value.type === "Literal" && value.value === null) return true;
  return value.type === "Identifier" && value.name === "undefined" && isUnshadowedGlobal(value, context);
}

function hasNonOpenAssertion(node: Node | null | undefined): boolean {
  let current = node ?? null;
  while (
    current !== null &&
    (isErasedExpression(current) || current.type === "ChainExpression" || current.type === "AwaitExpression")
  ) {
    if (
      (current.type === "TSAsExpression" || current.type === "TSTypeAssertion") &&
      !isOpenOrConstType(current.typeAnnotation)
    ) {
      return true;
    }
    current = current.type === "AwaitExpression" ? current.argument : current.expression;
  }
  return false;
}

function returnOwnerOf(returned: Node): ESTree.Function | ESTree.ArrowFunctionExpression | null {
  const parent = parentOf(returned);
  if (parent?.type === "ReturnStatement") return enclosingFunction(parent);
  return parent?.type === "ArrowFunctionExpression" && parent.body === returned ? parent : null;
}

/** Direct returned cast of `response.json()` (including passthrough chains) or `JSON.parse()`, or a bare return as the enclosing function's type parameter. */
function directReturnCastKind(
  call: ESTree.CallExpression,
  context: Context,
  isKnownLocalText: IsKnownLocalText,
): RawPayloadKind | null {
  const candidate = directPayloadCallCandidate(call);
  if (candidate === null) return null;
  const { returned, asserted } = climbReturnWrappers(call, candidate.kind, context);
  const owner = returnOwnerOf(returned);
  if (owner === null || (!asserted && !returnsTypeParameter(owner))) return null;
  if (candidate.kind === "response-json") {
    return isResponseSource(candidate.receiver, context, "typed-return") ? "response-json" : null;
  }
  return isJsonParseOfPeerText(call, candidate.receiver, context, isKnownLocalText) ? "json-parse" : null;
}

function directPayloadCallCandidate(
  call: ESTree.CallExpression,
): { readonly kind: RawPayloadKind; readonly receiver: Node } | null {
  const callee = unwrap(call.callee);
  if (call.typeArguments != null || callee?.type !== "MemberExpression") return null;
  const property = getPropertyName(callee);
  if (property === "json" && call.arguments.length === 0) return { kind: "response-json", receiver: callee.object };
  if (property === "parse" && isJsonIdentifier(callee.object)) return { kind: "json-parse", receiver: callee.object };
  return null;
}

function isJsonIdentifier(node: Node): boolean {
  const object = unwrap(node);
  return object?.type === "Identifier" && object.name === "JSON";
}

function climbReturnWrappers(
  call: Node,
  kind: RawPayloadKind,
  context: Context,
): { readonly returned: Node; readonly asserted: boolean } {
  let returned: Node = call;
  let asserted = false;
  for (let parent = parentOf(returned); parent !== null; parent = parentOf(returned)) {
    if (isErasedExpression(parent) || parent.type === "ChainExpression" || parent.type === "AwaitExpression") {
      if (isNonOpenAssertionNode(parent)) asserted = true;
      returned = parent;
      continue;
    }
    const chained: ESTree.CallExpression | null =
      kind === "response-json" ? passthroughPromiseCall(returned, parent, context) : null;
    if (chained === null) break;
    returned = chained;
  }
  return { returned, asserted };
}

function isNonOpenAssertionNode(node: Node): boolean {
  return (
    (node.type === "TSAsExpression" || node.type === "TSTypeAssertion") &&
    !isOpenOrConstType(node.typeAnnotation)
  );
}

function passthroughPromiseCall(node: Node, parent: Node, context: Context): ESTree.CallExpression | null {
  if (parent.type !== "MemberExpression" || parent.object !== node) return null;
  const outerCall = parentOf(parent);
  const method = getPropertyName(parent);
  if (
    outerCall?.type !== "CallExpression" ||
    outerCall.callee !== parent ||
    method === null ||
    !PROMISE_CHAIN_METHODS.has(method)
  ) {
    return null;
  }
  return method !== "then" || preservesFulfilledPayload(outerCall.arguments[0], context) ? outerCall : null;
}

/** The declared return type is `T` or `Promise<T>` for one of the function's own type parameters. */
function returnsTypeParameter(fn: ESTree.Function | ESTree.ArrowFunctionExpression): boolean {
  const names = new Set(fn.typeParameters?.params.map((parameter) => parameter.name.name));
  let type = fn.returnType?.typeAnnotation;
  if (type?.type === "TSTypeReference" && type.typeName.type === "Identifier" && type.typeName.name === "Promise") type = type.typeArguments?.params[0];
  return type?.type === "TSTypeReference" && type.typeName.type === "Identifier" && names.has(type.typeName.name);
}

/** The declared return type is `Promise<T>` where `T` matches one of `fn`'s own type parameters. */
function returnsPromiseTypeParameter(
  fn: ESTree.Function | ESTree.ArrowFunctionExpression,
  targetName: string,
): boolean {
  const params = fn.typeParameters?.params;
  if (params === undefined || !params.some((parameter) => parameter.name.name === targetName)) return false;
  const returnType = fn.returnType?.typeAnnotation;
  if (
    returnType?.type !== "TSTypeReference" ||
    returnType.typeName.type !== "Identifier" ||
    returnType.typeName.name !== "Promise"
  ) {
    return false;
  }
  const arg = returnType.typeArguments?.params[0];
  return arg?.type === "TSTypeReference" && arg.typeName.type === "Identifier" && arg.typeName.name === targetName;
}

/** Filesystem readers whose result is repo-local text, not a peer's payload. */
const FILE_READ_RE = /^(readFile|readFileSync|readJson|readJsonSync|readJSON)$/;

/** A direct filesystem reader expression, optionally wrapped in `await` or TS syntax. */
const isDirectLocalFileRead = (node: Node | null | undefined): boolean => {
  let current = unwrap(node);
  if (current?.type === "AwaitExpression") current = unwrap(current.argument);
  if (current?.type !== "CallExpression") return false;
  const callee = unwrap(current.callee);
  const name =
    callee?.type === "Identifier"
      ? callee.name
      : callee?.type === "MemberExpression"
        ? getPropertyName(callee)
        : null;
  return name !== null && FILE_READ_RE.test(name);
};

/** Exempt repository-local JSON read through a recognized filesystem reader. */
const isLocalFileRead = (node: Node | null | undefined): boolean => {
  let found = false;
  const visit = (current: Node | null | undefined): void => {
    if (found || current == null) return;
    if (isDirectLocalFileRead(current)) {
      found = true;
      return;
    }
    forEachOwnAstChild(current, (child) => {
      visit(child);
      return found;
    });
  };
  visit(node);
  return found;
};

/** Reads an assertion consumes or a validator inspects. */
const isExemptRead = (node: Node, context: Context): boolean => isInsideAssertion(node) || isValidationRead(node, context);

/** Validation and promise methods called on a payload are not field reads. */
const isPayloadMethodCall = (node: ESTree.MemberExpression): boolean => {
  const parent = parentOf(node);
  const method = getPropertyName(node);
  return parent?.type === "CallExpression" && parent.callee === node && method !== null &&
    (method === "parse" || method === "safeParse" || PROMISE_CHAIN_METHODS.has(method));
};

/** Assertion helpers whose argument is being checked, not consumed. */
const ASSERTION_CALLEE_RE = /^(expect|assert|should|invariant)$/;

/** Exempt reads consumed by an assertion such as `expect(value.id).toBe(1)`. */
const isInsideAssertion = (node: Node): boolean => {
  for (let current = parentOf(node); current !== null; current = parentOf(current)) {
    if (current.type !== "CallExpression") continue;
    let callee: Node = current.callee;
    while (callee.type === "MemberExpression") callee = callee.object;
    if (callee.type === "CallExpression") callee = callee.callee;
    if (callee.type === "Identifier" && ASSERTION_CALLEE_RE.test(callee.name)) return true;
  }
  return false;
};

/** Names that conventionally identify guards or validators. */
const GUARD_NAME_RE = /^(?:is|validate|parse|assert|decode|coerce)[A-Z]/;

const isArrayIsArrayCallee = (callee: Node): boolean =>
  callee.type === "MemberExpression" &&
  callee.object.type === "Identifier" &&
  callee.object.name === "Array" &&
  getPropertyName(callee) === "isArray";

/** Exempt a field read used by `typeof`, `Array.isArray`, or a named validator. */
const isValidationRead = (node: Node, context: Context): boolean => {
  let current: Node = node;
  let parent = parentOf(current);
  while (
    parent !== null &&
    (parent.type === "TSAsExpression" ||
      parent.type === "TSTypeAssertion" ||
      parent.type === "TSNonNullExpression" ||
      parent.type === "TSSatisfiesExpression" ||
      parent.type === "ChainExpression")
  ) {
    current = parent;
    parent = parentOf(parent);
  }
  if (parent === null) return false;
  if (parent.type === "UnaryExpression" && parent.operator === "typeof" && parent.argument === current) return true;
  if (parent.type !== "CallExpression" || !parent.arguments.some((arg) => arg === current)) return false;
  const callee = parent.callee;
  if (isArrayIsArrayCallee(callee)) return parent.arguments.length === 1;
  return callee.type === "Identifier" && GUARD_NAME_RE.test(callee.name) &&
    !(NON_VALIDATOR_GLOBALS.has(callee.name) && isUnshadowedGlobal(callee, context));
};

type ValidationPolarity = "valid-when-true" | "valid-when-false";

const NON_VALIDATOR_GLOBALS: ReadonlySet<string> = new Set([
  "Array",
  "BigInt",
  "Boolean",
  "Number",
  "Object",
  "String",
  "Symbol",
  "decodeURI",
  "decodeURIComponent",
  "isFinite",
  "isNaN",
  "parseFloat",
  "parseInt",
]);

const PRIMITIVE_TYPEOF_RESULTS: ReadonlySet<string> = new Set([
  "bigint",
  "boolean",
  "number",
  "string",
  "symbol",
]);

/** Whether `test` proves the primitive/array shape of the value `isSubject` matches, and on which branch. */
const validationPolarity = (
  test: Node,
  isSubject: (node: Node) => boolean,
  options: { readonly allowArray: boolean },
): ValidationPolarity | null => {
  if (test.type === "UnaryExpression" && test.operator === "!") {
    return invertValidationPolarity(validationPolarity(test.argument, isSubject, options));
  }
  if (test.type === "BinaryExpression") {
    const isSubjectTypeof = (node: Node): boolean =>
      node.type === "UnaryExpression" && node.operator === "typeof" && isSubject(node.argument);
    const left = test.left as Node;
    const matches =
      (isSubjectTypeof(left) && isPrimitiveTypeLiteral(test.right)) ||
      (isSubjectTypeof(test.right) && isPrimitiveTypeLiteral(left));
    return matches ? comparisonPolarity(test.operator) : null;
  }
  if (!options.allowArray || test.type !== "CallExpression" || test.arguments.length !== 1) return null;
  const [argument] = test.arguments;
  return argument !== undefined && argument.type !== "SpreadElement" && isSubject(argument) && isArrayIsArrayCallee(test.callee)
    ? "valid-when-true"
    : null;
};

/** What a check proves for the operands after it: `&&` reaches them when it is true, `||` when it is false. */
const OPERAND_POLARITY: Readonly<Record<ESTree.LogicalExpression["operator"], ValidationPolarity | null>> = {
  "&&": "valid-when-true",
  "||": "valid-when-false",
  "??": null,
};

const isPrimitiveTypeLiteral = (node: Node): boolean =>
  node.type === "Literal" && typeof node.value === "string" && PRIMITIVE_TYPEOF_RESULTS.has(node.value);

const comparisonPolarity = (operator: ESTree.BinaryExpression["operator"]): ValidationPolarity | null => {
  if (operator === "===" || operator === "==") return "valid-when-true";
  return operator === "!==" || operator === "!=" ? "valid-when-false" : null;
};

const outerValue = (node: Node): Node => {
  let current = node;
  for (
    let parent = parentOf(current);
    parent !== null && (isErasedExpression(parent) || parent.type === "ChainExpression") && parent.expression === current;
    parent = parentOf(current)
  ) {
    current = parent;
  }
  return current;
};

const isIndexAccess = (member: ESTree.MemberExpression): boolean => {
  if (!member.computed) return false;
  const property = getPropertyName(member);
  return property === null || /^\d+$/u.test(property);
};

const isDereferenced = (expr: Node): boolean => {
  const outer = outerValue(expr);
  const parent = parentOf(outer);
  if (parent === null) return false;
  if (
    (parent.type === "MemberExpression" && parent.object === outer) ||
    (parent.type === "CallExpression" && parent.callee === outer)
  ) {
    return true;
  }
  if (parent.type === "VariableDeclarator" && parent.init === outer) {
    return parent.id.type === "ObjectPattern" || parent.id.type === "ArrayPattern";
  }
  return parent.type === "AssignmentExpression" && parent.right === outer &&
    (parent.left.type === "ObjectPattern" || parent.left.type === "ArrayPattern");
};

const isElementAccessOf = (subject: Node): boolean => {
  const outer = outerValue(subject);
  const reader = parentOf(outer);
  return reader?.type === "MemberExpression" && reader.object === outer && isIndexAccess(reader) && isDereferenced(reader);
};

const nodeWithin = (node: Node, container: Node): boolean =>
  node.range[0] >= container.range[0] && node.range[1] <= container.range[1];

/** Walk enclosing branches, and with `joined` the operands before `node`, up to the function boundary, asking `polarityOf` for each test. */
const withinValidatedBranch = (
  node: Node,
  polarityOf: (test: Node) => ValidationPolarity | null,
  { variable, joined }: { readonly variable?: TsVariable | undefined; readonly joined?: true },
): boolean => {
  for (let current = parentOf(node); current !== null; current = parentOf(current)) {
    const validatedByBranch =
      (current.type === "ConditionalExpression" || current.type === "IfStatement") &&
      validatedBranchContains(node, current, polarityOf(current.test));
    const validatedByGuard =
      (current.type === "BlockStatement" || current.type === "Program") &&
      hasPrecedingRejectingGuard(node, current, polarityOf, variable);
    const validatedByOperand =
      joined && current.type === "LogicalExpression" && nodeWithin(node, current.right) &&
      OPERAND_POLARITY[current.operator] !== null && polarityOf(current.left) === OPERAND_POLARITY[current.operator];
    if (validatedByBranch || validatedByGuard || validatedByOperand) return true;
    if (isFunction(current)) return false;
  }
  return false;
};

function hasPrecedingRejectingGuard(
  node: Node,
  block: ESTree.BlockStatement | ESTree.Program,
  polarityOf: (test: Node) => ValidationPolarity | null,
  variable?: TsVariable,
): boolean {
  return (block.body as readonly Node[]).some(
    (candidate) =>
      candidate.type === "IfStatement" &&
      candidate.range[1] < node.range[0] &&
      polarityOf(candidate.test) === "valid-when-false" &&
      isAbruptTerminal(terminalStatement(candidate)) &&
      !hasWriteBetween(variable, candidate.range[1], node),
  );
}

function isEnclosingAssignmentWrite(writeNode: Node, readNode: Node): boolean {
  for (let current = parentOf(readNode); current !== null; current = parentOf(current)) {
    if (current.type === "AssignmentExpression" && nodeWithin(readNode, current.right) && nodeWithin(writeNode, current.left)) {
      return true;
    }
    if (isFunction(current)) return false;
  }
  return false;
}

function hasWriteBetween(variable: TsVariable | undefined, start: number, readNode: Node): boolean {
  return (
    variable?.references.some(
      (ref) =>
        ref.isWrite() &&
        ref.init !== true &&
        ref.identifier.range[0] > start &&
        ref.identifier.range[1] < readNode.range[0] &&
        !isEnclosingAssignmentWrite(ref.identifier, readNode),
    ) ?? false
  );
}

/** Whether a check joined with `&&` or `||` covers this binding or field of one, with no direct write to it in between. */
function followsJoinedCheck(
  subject: Node,
  variable: TsVariable,
  sourceCode: SourceCode,
  namedGuards: readonly Node[] = [],
): boolean {
  const property = subject.type === "MemberExpression" ? getPropertyName(subject) : undefined;
  if (property === null) return false;
  const isSubject = (node: Node): boolean => {
    const value = unwrap(node);
    if (property !== undefined && (value?.type !== "MemberExpression" || getPropertyName(value) !== property)) return false;
    const root = value?.type === "MemberExpression" && property !== undefined ? unwrap(value.object) : value;
    return root?.type === "Identifier" && findVariable(sourceCode.getScope(root), root.name) === variable;
  };
  const readsElement = isElementAccessOf(subject);
  const polarityOf = (test: Node): ValidationPolarity | null => {
    if (test.type === "UnaryExpression" && test.operator === "!") return invertValidationPolarity(polarityOf(test.argument));
    if (test.type === "LogicalExpression") {
      const proven = OPERAND_POLARITY[test.operator];
      return polarityOf(test.left) === proven || polarityOf(test.right) === proven ? proven : null;
    }
    if (namedGuards.includes(test)) return "valid-when-true";
    return validationPolarity(test, isSubject, { allowArray: !readsElement });
  };
  const invalidated = (test: Node): boolean =>
    property === undefined && namedGuards.length === 0
      ? hasWriteBetween(variable, test.range[0], subject)
      : isWrittenBetween(variable, test.range[0], subject, property);
  return withinValidatedBranch(subject, (test) => invalidated(test) ? null : polarityOf(test), { joined: true });
}

/** Whether the binding or a relevant member is written between two offsets. */
const isWrittenBetween = (variable: TsVariable, start: number, readNode: Node, property?: string): boolean =>
  hasWriteBetween(variable, start, readNode) || variable.references.some(({ identifier }) => {
    if (identifier.range[0] <= start || identifier.range[1] >= readNode.range[0]) return false;
    const member = parentOf(outerExpression(identifier));
    if (member?.type !== "MemberExpression" || !writtenMember(member) || isEnclosingAssignmentWrite(identifier, readNode)) return false;
    if (property === undefined) return true;
    const writtenProp = getPropertyName(member);
    return writtenProp === null || writtenProp === property;
  });

/** Whether this use is dominated by a branch that validates the whole binding. */
const isUseWithinValidatedBranch = (node: Node, variable: TsVariable, sourceCode: SourceCode): boolean => {
  const readsElement = node.type === "MemberExpression"
    ? isIndexAccess(node) && isDereferenced(node)
    : isElementAccessOf(node);
  const isSubject = (candidate: Node): boolean => {
    const value = unwrap(candidate);
    return value?.type === "Identifier" && findVariable(sourceCode.getScope(value), value.name) === variable;
  };
  return withinValidatedBranch(
    node,
    (test) => hasWriteBetween(variable, test.range[0], node) ? null : validationPolarity(test, isSubject, { allowArray: !readsElement }),
    { variable },
  );
};

/** Whether this field use is dominated by validation of the identical field. */
const isMemberUseWithinValidatedBranch = (
  node: ESTree.MemberExpression,
  variable: TsVariable,
  sourceCode: SourceCode,
): boolean => {
  const property = getPropertyName(node);
  if (property === null) return false;
  const readsElement = isElementAccessOf(node);
  const isSubject = (candidate: Node): boolean => {
    const value = unwrap(candidate);
    if (value?.type !== "MemberExpression" || getPropertyName(value) !== property) return false;
    const object = unwrap(value.object);
    return object?.type === "Identifier" && findVariable(sourceCode.getScope(object), object.name) === variable;
  };
  return withinValidatedBranch(
    node,
    (test) => isWrittenBetween(variable, test.range[0], node, property) ? null : validationPolarity(test, isSubject, { allowArray: !readsElement }),
    { variable },
  );
};

/**
 * A field extracted into a same-scope `const` is safe only when every later use
 * is either its validation test or confined to the proven-valid branch.
 */
const isFullyValidatedExtractedBinding = (
  member: ESTree.MemberExpression,
  source: TsVariable,
  context: Context,
): boolean => {
  const declarator = parentOf(member);
  if (declarator?.type !== "VariableDeclarator" || declarator.init !== member || declarator.id.type !== "Identifier") return false;
  const declaration = parentOf(declarator);
  if (declaration?.type !== "VariableDeclaration" || declaration.kind !== "const") return false;
  const declared = context.sourceCode.getDeclaredVariables(declarator)[0];
  return declared !== undefined && declared.scope === source.scope && onlyValidatedUses(tsVariable(declared), declarator, context);
};

/** Every use of `extracted` outside its declarator validates it or sits in its proven-valid branch, and at least one is such a branch use. */
const onlyValidatedUses = (extracted: TsVariable, declarator: ESTree.VariableDeclarator, context: Context): boolean => {
  let hasValueUse = false;
  for (const reference of extracted.references) {
    const identifier = reference.identifier as Node;
    if (identifier.type !== "Identifier") return false;
    if (nodeWithin(identifier, declarator) || isValidationRead(identifier, context)) continue;
    hasValueUse = true;
    if (!isUseWithinValidatedBranch(identifier, extracted, context.sourceCode) && !followsJoinedCheck(identifier, extracted, context.sourceCode)) return false;
  }
  return hasValueUse;
};

const enclosingCatchClause = (node: Node): ESTree.CatchClause | null => {
  for (let current = parentOf(node); current !== null; current = parentOf(current)) {
    if (current.type === "CatchClause") return current;
    if (isFunction(current)) return null;
  }
  return null;
};

/** Detect calls in boolean-test positions, including logical wrappers. */
const isGuardTestPosition = (node: Node): boolean => {
  let current: Node = node;
  let parent = parentOf(current);
  while (parent !== null) {
    switch (parent.type) {
      case "UnaryExpression":
      case "LogicalExpression":
      case "ChainExpression":
        current = parent;
        parent = parentOf(parent);
        continue;
      case "IfStatement":
      case "ConditionalExpression":
      case "WhileStatement":
      case "DoWhileStatement":
      case "ForStatement":
        return parent.test === current;
      default:
        return false;
    }
  }
  return false;
};

const unvalidatedVariableRef = (
  node: Node | null | undefined,
  scope: Scope,
  tracked: ReadonlySet<TsVariable>,
): TsVariable | null => {
  const unwrapped = unwrap(node);
  if (unwrapped === null || unwrapped.type !== "Identifier") return null;
  const variable = findVariable(scope, unwrapped.name);
  return variable !== null && tracked.has(variable) ? variable : null;
};

function invertValidationPolarity(polarity: ValidationPolarity | null): ValidationPolarity | null {
  if (polarity === "valid-when-true") return "valid-when-false";
  return polarity === "valid-when-false" ? "valid-when-true" : null;
}

function validatedBranchContains(
  node: Node,
  branch: ESTree.IfStatement | ESTree.ConditionalExpression,
  polarity: ValidationPolarity | null,
): boolean {
  return (polarity === "valid-when-true" && nodeWithin(node, branch.consequent)) ||
    (polarity === "valid-when-false" && branch.alternate !== null && nodeWithin(node, branch.alternate));
}

function followsInSameContainer(use: Node, preceding: Node): boolean {
  const container = parentOf(preceding);
  let statement = use;
  for (let parent = parentOf(statement); parent !== null && parent !== container && parent.type !== "Program"; parent = parentOf(statement)) {
    if (isFunction(statement)) return false;
    statement = parent;
  }
  return parentOf(statement) === container && statement.range[0] > preceding.range[1];
}

function terminalStatement(branch: ESTree.IfStatement): Node | undefined {
  const consequent = branch.consequent as Node;
  return consequent.type === "BlockStatement" ? (consequent.body as readonly Node[]).at(-1) : consequent;
}

function isAbruptTerminal(node: Node | undefined): boolean {
  return node?.type === "ThrowStatement" || node?.type === "ReturnStatement";
}

/** Predicates (`isX`, `hasX`) only guard as branch tests; any other named guard statement asserts what follows it. */
const PREDICATE_NAME_RE = /^(?:is|has)[A-Z]/u;

function guardDominates(sourceCode: SourceCode, use: Node, call: ESTree.CallExpression): boolean {
  if (sourceCode.getScope(use).variableScope !== sourceCode.getScope(call).variableScope) return false;
  const { test, positive } = guardTest(call);
  const dominated = branchGuardDominates(use, test, positive);
  if (dominated !== null) return dominated;
  const statement = parentOf(call);
  return statement?.type === "ExpressionStatement" && call.callee.type === "Identifier" &&
    !PREDICATE_NAME_RE.test(call.callee.name) && followsInSameContainer(use, statement);
}

/** The outermost test a guard call decides through `!` and `&&`, and whether that test being true means the guard passed. */
function guardTest(call: ESTree.CallExpression): { readonly test: Node; readonly positive: boolean } {
  let test: Node = call;
  let positive = true;
  for (let parent = parentOf(test); parent?.type === "UnaryExpression" && parent.operator === "!"; parent = parentOf(test)) {
    positive = !positive;
    test = parent;
  }
  for (let parent = parentOf(test); positive && parent?.type === "LogicalExpression" && parent.operator === "&&"; parent = parentOf(test)) {
    test = parent;
  }
  return { test, positive };
}

/** Whether a guard that is a branch test dominates `use`; null when it is no branch test or proves nothing there. */
function branchGuardDominates(use: Node, test: Node, positive: boolean): boolean | null {
  const branch = parentOf(test);
  if (branch?.type === "IfStatement" && branch.test === test) return ifGuardDominates(use, branch, positive);
  if (branch?.type === "ConditionalExpression" && branch.test === test) return nodeWithin(use, positive ? branch.consequent : branch.alternate);
  if (positive && branch?.type === "WhileStatement" && branch.test === test) return nodeWithin(use, branch.body);
  return null;
}

function ifGuardDominates(use: Node, branch: ESTree.IfStatement, positive: boolean): boolean | null {
  if (positive && nodeWithin(use, branch.consequent) || !positive && branch.alternate !== null && nodeWithin(use, branch.alternate)) return true;
  if (!positive && isAbruptTerminal(terminalStatement(branch))) return followsInSameContainer(use, branch);
  return null;
}

export default defineRule({
  meta: {
    type: "problem",
    docs: {
      description:
        "Validate external JSON before accessing its fields or returning a typed HTTP payload.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      unparsedJsonAccess:
        "Review property access on parsed JSON without a recognized validation boundary. For external payloads, validate before reading fields; validator implementations need manual review, not a recursive schema rewrite.",
      assertedResponseReturn:
        "The type argument on response.json() does not validate the HTTP body. Decode the body with a runtime schema before returning the typed payload.",
      assertedResponseCast:
        "A type assertion on response.json() does not validate the HTTP body. Take a schema and return `schema.parse(await response.json())` instead.",
      assertedJsonParseCast:
        "A type assertion on JSON.parse() does not validate the parsed value. Validate the payload with a runtime schema before returning it.",
      assertedNullishGenericReturn:
        "Do not return `null as T` or `undefined as T` from a generic `Promise<T>` helper; accept a runtime schema or expose a dedicated void method.",
    },
  },
  createOnce(context) {
    const unvalidatedVariables = new Set<TsVariable>();
    const typedReturnKind = new Map<TsVariable, RawPayloadKind>();
    const castPayloadVariables = new Set<TsVariable>();
    const aliasGroups = new Map<TsVariable, Set<TsVariable>>();
    const localFileTextVariables = new Set<TsVariable>();
    const namedGuards = new Map<TsVariable, ESTree.CallExpression[]>();
    const catchSafeClauses = new Map<TsVariable, ESTree.CatchClause>();

    const isSafeInCatch = (variable: TsVariable, read: Node): boolean => {
      const clause = catchSafeClauses.get(variable);
      return clause !== undefined && nodeWithin(read, clause);
    };

    const declaredVariables = (node: ESTree.VariableDeclarator): TsVariable[] =>
      context.sourceCode.getDeclaredVariables(node).map(tsVariable);

    /** Resolve a same-scope binding already proven to hold repository-local file text. */
    const localFileTextRef = (node: Node | null | undefined, scope: Scope): TsVariable | null => {
      const unwrapped = unwrap(node);
      if (unwrapped?.type !== "Identifier") return null;
      const variable = findVariable(scope, unwrapped.name);
      return variable !== null && localFileTextVariables.has(variable) ? variable : null;
    };

    const isLocalTextIn = (scope: Scope): IsKnownLocalText => (candidate) => localFileTextRef(candidate, scope) !== null;

    /** Record direct file reads and simple same-scope aliases; detach on every other write. */
    const updateLocalFileText = (target: TsVariable, value: Node | null | undefined, scope: Scope): void => {
      const source = localFileTextRef(value, scope);
      if (isDirectLocalFileRead(value) || (source !== null && source.scope === target.scope)) {
        localFileTextVariables.add(target);
      } else {
        localFileTextVariables.delete(target);
      }
    };

    /** Stop tracking one binding without changing aliases of its previous value. */
    const clearBinding = (variable: TsVariable): void => {
      unvalidatedVariables.delete(variable);
      typedReturnKind.delete(variable);
      castPayloadVariables.delete(variable);
      namedGuards.delete(variable);
      catchSafeClauses.delete(variable);
      const group = aliasGroups.get(variable);
      aliasGroups.delete(variable);
      group?.delete(variable);
    };

    /** A validation read proves the shared payload behind every simple local alias. */
    const clearAliasGroup = (variable: TsVariable): void => {
      const group = aliasGroups.get(variable);
      if (group === undefined) {
        unvalidatedVariables.delete(variable);
        typedReturnKind.delete(variable);
        castPayloadVariables.delete(variable);
        catchSafeClauses.delete(variable);
        return;
      }
      for (const alias of group) {
        unvalidatedVariables.delete(alias);
        typedReturnKind.delete(alias);
        castPayloadVariables.delete(alias);
        catchSafeClauses.delete(alias);
        aliasGroups.delete(alias);
      }
      group.clear();
    };

    /** Require every destructured binding to be validated. */
    const isFullyNarrowedPattern = (declared: readonly TsVariable[]): boolean =>
      declared.length > 0 &&
      declared.every((variable) =>
        variable.references.some((reference) => isValidationRead(reference.identifier, context)) && variable.references.every((reference) => {
          const identifier = reference.identifier as Node;
          if (reference.init === true) return true;
          if (reference.isWrite() || identifier.type !== "Identifier") return false;
          return isValidationRead(identifier, context) || isUseWithinValidatedBranch(identifier, variable, context.sourceCode) ||
            followsJoinedCheck(identifier, variable, context.sourceCode);
        }),
      );

    const trackBindingValue = (
      variable: TsVariable,
      value: Node | null | undefined,
      scope: Scope,
      clearOnMiss: boolean,
    ): boolean => {
      const isLocalText = isLocalTextIn(scope);
      const fieldPayload = rawPayloadKind(value, context, isLocalText, "field-access") !== null;
      const returnKind = rawPayloadKind(value, context, isLocalText, "typed-return");
      if (fieldPayload || returnKind !== null) {
        trackRawBinding(variable, { fieldPayload, returnKind, asserted: hasNonOpenAssertion(value) });
        return true;
      }
      const source = trackedVariableRef(value, scope);
      if (source !== null) {
        trackAlias(variable, source, hasNonOpenAssertion(value));
        return true;
      }
      if (clearOnMiss) clearBinding(variable);
      return false;
    };

    /** Reassignment to a fresh payload detaches the binding from any older aliases. */
    function trackRawBinding(
      variable: TsVariable,
      payload: { readonly fieldPayload: boolean; readonly returnKind: RawPayloadKind | null; readonly asserted: boolean },
    ): void {
      clearBinding(variable);
      const group = new Set([variable]);
      aliasGroups.set(variable, group);
      if (payload.fieldPayload) unvalidatedVariables.add(variable);
      if (payload.returnKind !== null) {
        typedReturnKind.set(variable, payload.returnKind);
        if (payload.asserted) castPayloadVariables.add(variable);
      }
    }

    /** Track `target = source` as two bindings of the same unvalidated payload. */
    function trackAlias(target: TsVariable, source: TsVariable, asserted: boolean): void {
      if (target === source) {
        if (asserted && typedReturnKind.has(target)) castPayloadVariables.add(target);
        return;
      }
      const group = aliasGroups.get(source) ?? new Set([source]);
      if (aliasGroups.get(target) === group) {
        if (asserted && typedReturnKind.has(target)) castPayloadVariables.add(target);
        return;
      }
      clearBinding(target);
      if (unvalidatedVariables.has(source)) unvalidatedVariables.add(target);
      const kind = typedReturnKind.get(source);
      if (kind !== undefined) {
        typedReturnKind.set(target, kind);
        if (asserted || castPayloadVariables.has(source)) castPayloadVariables.add(target);
      }
      const sourceGuards = namedGuards.get(source);
      if (sourceGuards !== undefined) {
        const merged = new Set([...(namedGuards.get(target) ?? []), ...sourceGuards]);
        namedGuards.set(target, [...merged]);
      }
      group.add(target);
      aliasGroups.set(source, group);
      aliasGroups.set(target, group);
    }

    function trackedVariableRef(node: Node | null | undefined, scope: Scope): TsVariable | null {
      const source = beforePassthrough(node, context, { conditionals: false });
      if (source?.type !== "Identifier") return null;
      const variable = findVariable(scope, source.name);
      return variable !== null && !isSafeInCatch(variable, source) &&
        (unvalidatedVariables.has(variable) || typedReturnKind.has(variable))
        ? variable
        : null;
    }

    /** Destructuring a raw payload, unless `narrowed`, or an alias of one reads its fields without validation. */
    const reportUnvalidatedDestructuring = (
      target: Node,
      value: Node | null,
      scope: Scope,
      narrowed: () => boolean,
    ): void => {
      if (isRawPayloadSource(value, context, isLocalTextIn(scope))) {
        if (!narrowed()) context.report({ node: target, messageId: "unparsedJsonAccess" });
        return;
      }
      const variable = unvalidatedVariableRef(value, scope, unvalidatedVariables);
      if (variable === null || isSafeInCatch(variable, target)) return;
      context.report({ node: target, messageId: "unparsedJsonAccess" });
      clearAliasGroup(variable);
    };

    /** Bind the first parameter of an inline `then` handler to the payload of its promise. */
    const trackFulfilledParameter = (node: ESTree.CallExpression): void => {
      const handler = unwrap(node.arguments[0]);
      if (handler === null || !isFunction(handler)) return;
      const promise = promiseOfCallback(handler);
      if (promise === null) return;
      const [first] = handler.params;
      const target = first?.type === "AssignmentPattern" ? first.left : first;
      const scope = context.sourceCode.getScope(node);
      const variables = context.sourceCode.getDeclaredVariables(handler).map(tsVariable)
        .filter((variable) => target !== undefined && variable.defs.some((definition) => nodeWithin(definition.name, target)));
      const [variable] = variables;
      if (target?.type === "Identifier" && variable !== undefined) {
        trackBindingValue(variable, promise, scope, false);
        typedReturnKind.delete(variable); // Handing the payload on whole is not checked here.
      } else if (target?.type === "ObjectPattern" || target?.type === "ArrayPattern") {
        reportUnvalidatedDestructuring(target, promise, scope, () => isFullyNarrowedPattern(variables));
      }
    };

    /** A `then`, `catch` or `finally` call on a variable holding a payload promise, unless the function returns it under a claimed type. */
    const isPromiseStep = (node: ESTree.MemberExpression, variable: TsVariable): boolean => {
      const [definition] = variable.defs;
      const method = getPropertyName(node);
      if (definition?.type !== "Variable" || method === null || !PROMISE_CHAIN_METHODS.has(method) || !isPayloadMethodCall(node) ||
        variable.references.some((reference) => reference.isWrite() && reference.init !== true)) return false;
      const value = unwrap((definition.node as ESTree.VariableDeclarator).init);
      if (value?.type !== "CallExpression" || rawPayloadKind(value, context, () => false, "field-access") !== "response-json") return false;
      const { returned, asserted } = climbReturnWrappers(node.object, "response-json", context);
      const owner = returnOwnerOf(returned);
      return owner === null || !asserted && !returnsTypeParameter(owner);
    };

    const isGuardedVariable = (variable: TsVariable, use: Node): boolean =>
      Boolean(namedGuards.get(variable)?.some((call) => guardDominates(context.sourceCode, use, call))) ||
      isUseWithinValidatedBranch(use, variable, context.sourceCode);

    const isValidatedUse = (node: ESTree.MemberExpression, variable: TsVariable): boolean => {
      if (isGuardedVariable(variable, node)) return true;
      return isMemberUseWithinValidatedBranch(node, variable, context.sourceCode) ||
        followsJoinedCheck(node.object, variable, context.sourceCode, namedGuards.get(variable)) ||
        followsJoinedCheck(node, variable, context.sourceCode) ||
        isFullyValidatedExtractedBinding(node, variable, context);
    };

    const checkReturnedPayload = (expr: Node, owner: ESTree.Function | ESTree.ArrowFunctionExpression): void => {
      const asserted = hasNonOpenAssertion(expr);
      let unwrapped = unwrap(expr);
      if (unwrapped?.type === "AwaitExpression") unwrapped = unwrap(unwrapped.argument);
      if (unwrapped?.type !== "Identifier") return;
      const variable = findVariable(context.sourceCode.getScope(unwrapped), unwrapped.name);
      const kind = variable !== null ? typedReturnKind.get(variable) : undefined;
      if (
        variable === null ||
        kind === undefined ||
        isSafeInCatch(variable, unwrapped) ||
        isGuardedVariable(variable, unwrapped) ||
        (!asserted && !castPayloadVariables.has(variable) && !returnsTypeParameter(owner))
      ) {
        return;
      }
      context.report({
        node: expr,
        messageId: kind === "json-parse" ? "assertedJsonParseCast" : "assertedResponseCast",
      });
      clearAliasGroup(variable);
    };

    const checkNullishGenericReturn = (node: ESTree.TSAsExpression | ESTree.TSTypeAssertion): void => {
      if (!isNullishLiteral(node.expression, context)) return;
      const target = node.typeAnnotation;
      if (target.type !== "TSTypeReference" || target.typeName.type !== "Identifier") return;
      const owner = returnOwnerOf(outerExpression(node));
      if (owner !== null && returnsPromiseTypeParameter(owner, target.typeName.name)) {
        context.report({ node, messageId: "assertedNullishGenericReturn" });
      }
    };

    const recordGuardCall = (node: ESTree.CallExpression): void => {
      if (
        (unvalidatedVariables.size === 0 && typedReturnKind.size === 0) ||
        node.callee.type !== "Identifier" ||
        (NON_VALIDATOR_GLOBALS.has(node.callee.name) && isUnshadowedGlobal(node.callee, context)) ||
        (!GUARD_NAME_RE.test(node.callee.name) && !isGuardTestPosition(node))
      ) {
        return;
      }
      const scope = context.sourceCode.getScope(node);
      for (const arg of node.arguments) {
        if (arg.type === "SpreadElement") continue;
        const unwrapped = unwrap(arg);
        if (unwrapped === null || unwrapped.type !== "Identifier") continue;
        const variable = findVariable(scope, unwrapped.name);
        if (variable === null) continue;
        for (const alias of aliasGroups.get(variable) ?? [variable]) {
          const guards = namedGuards.get(alias) ?? [];
          guards.push(node);
          namedGuards.set(alias, guards);
        }
      }
    };

    const mayReadPayload = (object: Node): boolean =>
      object.type === "Identifier"
        ? unvalidatedVariables.size > 0
        : object.type === "CallExpression" ||
          object.type === "AwaitExpression" ||
          object.type === "LogicalExpression" ||
          object.type === "ConditionalExpression";

    return {
      before() {
        unvalidatedVariables.clear();
        typedReturnKind.clear();
        castPayloadVariables.clear();
        aliasGroups.clear();
        localFileTextVariables.clear();
        namedGuards.clear();
        catchSafeClauses.clear();
        // Fixtures and generated clients own validation at a different boundary.
        const file = { filename: context.filename, cwd: context.cwd };
        if (isTestFile(file) || isScriptFile(file) || isGeneratedFile(file, context.sourceCode.text)) return false;
        return undefined;
      },
      VariableDeclarator(node) {
        const scope = context.sourceCode.getScope(node);
        if (node.id.type === "Identifier") {
          const variable = declaredVariables(node)[0];
          if (variable !== undefined) {
            updateLocalFileText(variable, node.init, scope);
            trackBindingValue(variable, node.init, scope, false);
          }
          return;
        }
        if (node.id.type === "ObjectPattern" || node.id.type === "ArrayPattern") {
          reportUnvalidatedDestructuring(node.id, node.init, scope, () => isFullyNarrowedPattern(declaredVariables(node)));
        }
      },
      AssignmentExpression(node) {
        const scope = context.sourceCode.getScope(node);
        const left = node.left as Node;
        if (left.type === "Identifier") {
          const variable = findVariable(scope, left.name);
          if (variable === null) return;
          updateLocalFileText(variable, node.right, scope);
          const catchClause = enclosingCatchClause(node);
          const tryStatement = catchClause !== null ? parentOf(catchClause) : null;
          const tryExits = tryStatement?.type === "TryStatement" && unconditionallyTerminates(tryStatement.block);
          const tracked = trackBindingValue(variable, node.right, scope, catchClause === null || tryExits);
          if (catchClause !== null && !tryExits && !tracked && (unvalidatedVariables.has(variable) || typedReturnKind.has(variable))) {
            catchSafeClauses.set(variable, catchClause);
          }
          return;
        }
        if (left.type === "ObjectPattern" || left.type === "ArrayPattern") {
          reportUnvalidatedDestructuring(left, node.right, scope, () => false);
        }
      },
      CallExpression(node) {
        trackFulfilledParameter(node);
        if (returnsAssertedResponseJson(node, context)) context.report({ node, messageId: "assertedResponseReturn" });
        const castKind = directReturnCastKind(
          node,
          context,
          (candidate) => localFileTextRef(candidate, context.sourceCode.getScope(node)) !== null,
        );
        if (castKind !== null) {
          context.report({
            node,
            messageId: castKind === "json-parse" ? "assertedJsonParseCast" : "assertedResponseCast",
          });
        }
        recordGuardCall(node);
      },
      TSAsExpression: checkNullishGenericReturn,
      TSTypeAssertion: checkNullishGenericReturn,
      ReturnStatement(node) {
        if (typedReturnKind.size === 0 || node.argument === null) return;
        const owner = enclosingFunction(node);
        if (owner !== null) checkReturnedPayload(node.argument, owner);
      },
      ArrowFunctionExpression(node) {
        if (typedReturnKind.size === 0 || node.body.type === "BlockStatement") return;
        checkReturnedPayload(node.body, node);
      },
      MemberExpression(node) {
        const obj = unwrap(node.object);
        // Only a raw payload call or a tracked binding can be read here; skip the scope and ancestor walks otherwise.
        if (obj === null || !mayReadPayload(obj)) return;
        const scope = context.sourceCode.getScope(node);
        if (isRawPayloadSource(obj, context, isLocalTextIn(scope))) {
          if (!isPayloadMethodCall(node) && !isExemptRead(node, context)) context.report({ node, messageId: "unparsedJsonAccess" });
          return;
        }
        const variable = unvalidatedVariableRef(obj, scope, unvalidatedVariables);
        if (variable === null || isSafeInCatch(variable, node) || isExemptRead(node, context) || isPromiseStep(node, variable) || isValidatedUse(node, variable)) return;
        context.report({ node, messageId: "unparsedJsonAccess" });
        clearAliasGroup(variable);
      },
    };
  },
});
