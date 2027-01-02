/**
 * @fileoverview no-cors-wildcard-with-credentials — wildcard CORS origins cannot serve credentialed responses.
 *
 * Port of the 18.x `no-cors-wildcard-with-credentials` rule. The rule is
 * untyped, so the port covers all of it.
 */

import type { Definition, Reference, Variable } from "@oxlint/plugins";

import { defineRule, tsReference, type ESTree, type Node, type ObjectPropertyNode, type SourceCode } from "../types.js";
import { isFunction, outerExpression, parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { importSpecifierName } from "../utils/import-specifier-name.js";
import { isConstDeclaration, stableValueBinding, writtenMember } from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName, staticPropertyName, staticString } from "../utils/static-string.js";
import { isFastifyReceiver } from "./_fastify.js";

const NAME = "no-cors-wildcard-with-credentials";

type HeaderName = "access-control-allow-origin" | "access-control-allow-credentials";
type ReceiverKey = Variable | string;
type CorsLibrary = "express" | "hono" | "fastify";
type CorsMessageId = "corsWildcardWithCredentials" | "corsReflectsOriginWithCredentials";

const ACAO_HEADER = "access-control-allow-origin";
const ACAC_HEADER = "access-control-allow-credentials";
const HEADER_METHODS: ReadonlySet<string> = new Set(["set", "setHeader", "append", "delete", "removeHeader"]);
const CONTROL_STATEMENTS: ReadonlySet<string> = new Set([
  "BlockStatement", "IfStatement", "SwitchStatement", "TryStatement", "ForStatement",
  "ForInStatement", "ForOfStatement", "WhileStatement", "DoWhileStatement", "WithStatement", "LabeledStatement",
]);
const FUNCTION_TYPES: ReadonlySet<string> = new Set(["FunctionDeclaration", "FunctionExpression", "ArrowFunctionExpression"]);
const ALIAS_INITIALIZER_TYPES: ReadonlySet<string> = new Set([
  "Identifier", "MemberExpression", "AssignmentExpression", "ConditionalExpression", "LogicalExpression", "SequenceExpression",
]);
const SCALAR_HEADER_VALUE_TYPES: ReadonlySet<string> = new Set(["boolean", "number"]);
const HEADER_WHITESPACE_RE = /^[\t\n\r ]+|[\t\n\r ]+$/g;
const UNIVERSAL_ORIGIN_REGEXES: ReadonlySet<string> = new Set([".*", "^.*$", "(?:.*)", "^(?:.*)$"]);
const MUTATING_ARRAY_METHODS: ReadonlySet<string> = new Set(["push", "pop", "shift", "unshift", "splice", "fill", "copyWithin"]);
const OBJECT_MUTATORS: ReadonlySet<string> = new Set(["assign", "defineProperty", "defineProperties"]);
const REFLECT_MUTATORS: ReadonlySet<string> = new Set(["set", "deleteProperty"]);
const MAX_RESOLVE_DEPTH = 6;

interface ResolvedOptions {
  readonly entries: Map<string, Node>;
  readonly complete: boolean;
}

interface HeaderState {
  readonly values: Record<HeaderName, string | null | undefined>;
  origin: ESTree.CallExpression | null;
}

interface HeaderWrite {
  readonly receiver: ESTree.IdentifierReference;
  readonly header: string;
  readonly value: string | null;
  readonly append: boolean;
}

export default defineRule({
  meta: {
    type: "problem",
    docs: {
      description: "Review wildcard or reflecting CORS origins combined with an explicit credentials opt-in.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      corsWildcardWithCredentials: "A wildcard CORS origin blocks browser access to credentialed responses. Review the intended contract: use a trusted explicit origin for credentialed callers, or omit the credentials opt-in for a credentialless endpoint.",
      corsReflectsOriginWithCredentials: "Reflecting any request origin with credentials enabled exposes authenticated responses to untrusted origins. Restrict origin to an explicit allowlist of trusted origins, or disable credentials.",
    },
  },
  createOnce(context) {
    const importedCors = new Map<Variable, CorsLibrary>();
    const importedNamespaces = new Map<Variable, CorsLibrary>();
    const receiverProof = new Map<ReceiverKey, boolean>();

    function binding(node: ESTree.IdentifierReference | ESTree.BindingIdentifier): Variable | null {
      return findVariable(context.sourceCode.getScope(node), node.name);
    }

    function inspectCorsCall(node: ESTree.CallExpression): CorsMessageId | null {
      if (node.arguments.some(argument => argument.type === "SpreadElement")) return null;
      if (node.arguments.length === 1) {
        const [options] = node.arguments;
        const library = options === undefined ? null : officialCorsLibrary(node.callee);
        return library === null || options === undefined ? null : classifyCorsOptions(options, library, context.sourceCode);
      }
      if (node.arguments.length !== 2) return null;
      const [plugin, options] = node.arguments;
      const callee = unwrapExpression(node.callee);
      if (plugin === undefined || options === undefined ||
        callee.type !== "MemberExpression" || callee.optional ||
        staticPropertyName(callee, context.sourceCode) !== "register" ||
        !officialFastifyCorsPlugin(plugin) ||
        !isFastifyReceiver(callee.object, context.sourceCode)) return null;
      return classifyCorsOptions(options, "fastify", context.sourceCode);
    }

    function officialCorsLibrary(node: Node): "express" | "hono" | null {
      const value = unwrapExpression(node);
      if (value.type === "Identifier") {
        const variable = binding(value);
        const library = variable === null ? undefined : importedCors.get(variable);
        return library === "express" || library === "hono" ? library : null;
      }
      if (value.type !== "MemberExpression" || value.optional || value.computed ||
        value.property.type !== "Identifier" || value.property.name !== "cors" || value.object.type !== "Identifier") return null;
      const variable = binding(value.object);
      return variable !== null && importedNamespaces.get(variable) === "hono" ? "hono" : null;
    }

    function officialFastifyCorsPlugin(node: Node): boolean {
      const value = unwrapExpression(node);
      if (value.type === "Identifier") {
        const variable = binding(value);
        return variable !== null && importedCors.get(variable) === "fastify";
      }
      if (value.type !== "MemberExpression" || value.optional || value.computed ||
        value.property.type !== "Identifier" ||
        (value.property.name !== "default" && value.property.name !== "fastifyCors") ||
        value.object.type !== "Identifier") return false;
      const variable = binding(value.object);
      return variable !== null && importedNamespaces.get(variable) === "fastify";
    }

    function recordImports(node: ESTree.Program): void {
      for (const statement of node.body) {
        if (statement.type === "ImportDeclaration" && statement.importKind !== "type") recordImport(statement);
      }
    }

    function recordImport(node: ESTree.ImportDeclaration): void {
      for (const specifier of node.specifiers) {
        const role = importRole(specifier, node.source.value);
        if (role === null) continue;
        const variable = binding(specifier.local);
        if (variable === null || variable.references.some(reference => reference.isWrite())) continue;
        (role.kind === "namespace" ? importedNamespaces : importedCors).set(variable, role.library);
      }
    }

    function inspectSequence(node: ESTree.Program | ESTree.BlockStatement): void {
      const body = node.body as readonly Node[];
      if (body.some(statement => CONTROL_STATEMENTS.has(statement.type))) return;
      const states = new Map<ReceiverKey, HeaderState>();
      for (const statement of body) {
        if (statement.type === "ImportDeclaration" || statement.type === "FunctionDeclaration") continue;
        if (statement.type === "VariableDeclaration") {
          recordHeaderDeclaration(statement, states);
          continue;
        }
        const expression = statement.type === "ExpressionStatement" ? unwrapExpression(statement.expression) : null;
        if (expression?.type !== "CallExpression" || !applyHeaderWrite(expression, states)) states.clear();
      }
      for (const state of states.values()) {
        if (state.values[ACAO_HEADER] === "*" && state.values[ACAC_HEADER] === "true" && state.origin !== null) {
          context.report({ node: state.origin, messageId: "corsWildcardWithCredentials" });
        }
      }
    }

    function recordHeaderDeclaration(node: ESTree.VariableDeclaration, states: Map<ReceiverKey, HeaderState>): void {
      for (const declaration of node.declarations) {
        if (declaration.id.type === "Identifier" && declaration.init !== null && freshHeaders(declaration.init)) {
          const key = receiverKey(declaration.id);
          if (key !== null) states.set(key, { values: { [ACAO_HEADER]: null, [ACAC_HEADER]: null }, origin: null });
        } else if (declaration.id.type !== "Identifier" || (declaration.init !== null && unwrapExpression(declaration.init).type !== "Literal")) states.clear();
      }
    }

    function freshHeaders(node: Node): boolean {
      const value = unwrapExpression(node);
      if (value.type !== "NewExpression" || value.arguments.length !== 0) return false;
      const callee = unwrapExpression(value.callee);
      return callee.type === "Identifier" && callee.name === "Headers" && !binding(callee)?.defs.length;
    }

    function applyHeaderWrite(node: ESTree.CallExpression, states: Map<ReceiverKey, HeaderState>): boolean {
      const write = headerWrite(node);
      const key = write === null ? null : receiverKey(write.receiver);
      if (write === null || key === null) return false;
      let state = states.get(key);
      if (state === undefined) {
        state = { values: { [ACAO_HEADER]: undefined, [ACAC_HEADER]: undefined }, origin: null };
        states.set(key, state);
      }
      const { header, value } = write;
      if (header !== ACAO_HEADER && header !== ACAC_HEADER) return true;
      state.values[header] = write.append ? appendValue(state.values[header], value) : value;
      if (header === ACAO_HEADER) state.origin = node;
      return true;
    }

    function receiverKey(node: ESTree.IdentifierReference | ESTree.BindingIdentifier): ReceiverKey | null {
      const variable = binding(node);
      const key = variable ?? node.name;
      const cached = receiverProof.get(key);
      if (cached !== undefined) return cached ? key : null;
      const references = variable?.references ??
        context.sourceCode.scopeManager?.globalScope?.through.filter(reference => reference.identifier.name === node.name) ?? [];
      const unaliased = !variable?.defs.some(aliasDefinition) && references.every(headerReceiverReference);
      receiverProof.set(key, unaliased);
      return unaliased ? key : null;
    }

    return {
      before() {
        importedCors.clear();
        importedNamespaces.clear();
        receiverProof.clear();
        return undefined;
      },
      Program(node: ESTree.Program): void {
        recordImports(node);
        inspectSequence(node);
      },
      BlockStatement(node: ESTree.BlockStatement): void {
        const parent = parentOf(node);
        if (parent !== null && FUNCTION_TYPES.has(parent.type)) inspectSequence(node);
      },
      CallExpression(node: ESTree.CallExpression): void {
        // Only imported `cors` bindings count, and imports are recorded on `Program`.
        if (importedCors.size === 0 && importedNamespaces.size === 0 || node.optional) return;
        const messageId = inspectCorsCall(node);
        if (messageId !== null) context.report({ node, messageId });
      },
      ObjectExpression(node: ESTree.ObjectExpression): void {
        if (spreadOnly(node)) return;
        const properties = effectiveProperties(node);
        if (properties === null) return;
        const headers = new Map<string, string>();
        for (const [key, property] of properties) {
          const value = headerValue(property.value);
          if (value === null) return;
          const name = key.toLowerCase();
          if (name !== ACAO_HEADER && name !== ACAC_HEADER) continue;
          const previous = headers.get(name);
          headers.set(name, previous === undefined ? value : previous + ", " + value);
        }
        if (headers.get(ACAO_HEADER) === "*" && headers.get(ACAC_HEADER) === "true") {
          context.report({ node, messageId: "corsWildcardWithCredentials" });
        }
      },
    };
  },
});

interface ImportRole {
  readonly kind: "function" | "namespace";
  readonly library: CorsLibrary;
}

function importRole(specifier: ESTree.ImportDeclarationSpecifier, module: string): ImportRole | null {
  if (module === "hono/cors" && specifier.type === "ImportNamespaceSpecifier") return { kind: "namespace", library: "hono" };
  if (module === "@fastify/cors" && specifier.type === "ImportNamespaceSpecifier") return { kind: "namespace", library: "fastify" };
  if (module === "cors" && specifier.type === "ImportDefaultSpecifier") return { kind: "function", library: "express" };
  if (module === "@fastify/cors" && specifier.type === "ImportDefaultSpecifier") return { kind: "function", library: "fastify" };
  if (specifier.type !== "ImportSpecifier" || specifier.importKind === "type") return null;
  const name = importSpecifierName(specifier);
  if (module === "cors" && name === "default") return { kind: "function", library: "express" };
  if (module === "hono/cors" && name === "cors") return { kind: "function", library: "hono" };
  if (module === "@fastify/cors" && (name === "default" || name === "fastifyCors")) return { kind: "function", library: "fastify" };
  return null;
}

function aliasDefinition(definition: Definition): boolean {
  if (definition.type !== "Variable") return false;
  const declarator = definition.node;
  if (declarator.type !== "VariableDeclarator") return false;
  if (declarator.id.type !== "Identifier") return true;
  const initializer = declarator.init;
  return initializer !== null && ALIAS_INITIALIZER_TYPES.has(unwrapExpression(initializer).type);
}

function headerReceiverReference(reference: Reference): boolean {
  if (typeReference(reference)) return true;
  if (reference.isWrite()) return reference.init === true;
  const member = parentOf(reference.identifier);
  if (member?.type !== "MemberExpression" || member.object !== reference.identifier || member.optional ||
    !HEADER_METHODS.has(getPropertyName(member) ?? "")) return false;
  const call = parentOf(member);
  return call?.type === "CallExpression" && call.callee === member && !call.optional;
}

function typeReference(reference: Reference): boolean {
  if (tsReference(reference).isValueReference === false) return true;
  let typeParent = parentOf(reference.identifier);
  while (typeParent?.type === "TSQualifiedName") typeParent = parentOf(typeParent);
  return typeParent?.type === "TSTypeQuery";
}

/** A header-bag method call on a plain identifier, with a static name and (unless removing) a static value. */
function headerWrite(node: ESTree.CallExpression): HeaderWrite | null {
  const callee = unwrapExpression(node.callee);
  if (node.optional || callee.type !== "MemberExpression" || callee.optional || callee.object.type !== "Identifier") return null;
  const method = getPropertyName(callee) ?? "";
  if (!HEADER_METHODS.has(method)) return null;
  const removal = method === "delete" || method === "removeHeader";
  if (node.arguments.length !== (removal ? 1 : 2)) return null;
  const name = staticString(node.arguments[0]);
  const value = removal ? null : headerValue(node.arguments[1]);
  if (name === null || (!removal && value === null)) return null;
  return { receiver: callee.object, header: name.toLowerCase(), value, append: method === "append" };
}

function classifyCorsOptions(argument: Node, library: CorsLibrary, source: SourceCode): CorsMessageId | null {
  const resolved = resolveCorsOptionsObject(argument, source, new Set(), 0);
  if (resolved === null) return null;
  const credentials = resolved.entries.get("credentials");
  if (credentials === undefined || !isBooleanTrue(resolveConstValue(credentials, source, new Set(), 0))) return null;
  return classifyOriginOption(resolved.entries.get("origin"), resolved.complete, library, source);
}

function classifyOriginOption(
  originNode: Node | undefined,
  complete: boolean,
  library: CorsLibrary,
  source: SourceCode,
): CorsMessageId | null {
  if (originNode === undefined) return complete ? "corsWildcardWithCredentials" : null;
  const value = resolveConstValue(originNode, source, new Set(), 0);
  if (isUndefinedValue(value, source) || staticString(value) === "*") return "corsWildcardWithCredentials";
  if (library !== "hono" && (isBooleanTrue(value) || isUniversalOriginRegex(value, source) ||
    (value.type === "ArrayExpression" && arrayReflectsAnyOrigin(value, source, new Set(), 0)))) {
    return "corsReflectsOriginWithCredentials";
  }
  return isFunction(value) ? classifyOriginFunction(value, library, source) : null;
}

function classifyOriginFunction(
  fn: ESTree.Function | ESTree.ArrowFunctionExpression,
  library: CorsLibrary,
  source: SourceCode,
): CorsMessageId | null {
  if (fn.generator || fn.body === null) return null;
  const scope = source.getScope(fn.body);
  const firstParam = stableParameterBinding(fn.params[0], scope);
  if (library === "hono" || library === "fastify") {
    const returned = singleReturnExpression(fn);
    if (returned !== null) {
      const verdict = classifyReturnedOrigin(returned, firstParam, library, source);
      if (verdict !== null) return verdict;
    }
  }
  if (library === "express" || library === "fastify") {
    return classifyCallbackOrigin(fn, firstParam, scope, source);
  }
  return null;
}

function classifyReturnedOrigin(
  expression: Node,
  originParam: Variable | null,
  library: "hono" | "fastify",
  source: SourceCode,
): CorsMessageId | null {
  const value = resolveConstValue(expression, source, new Set(), 0);
  if (staticString(value) === "*") return "corsWildcardWithCredentials";
  if (library === "fastify" && isBooleanTrue(value)) return "corsReflectsOriginWithCredentials";
  return isOriginReflectionExpression(value, originParam, source) ? "corsReflectsOriginWithCredentials" : null;
}

function classifyCallbackOrigin(
  fn: ESTree.Function | ESTree.ArrowFunctionExpression,
  originParam: Variable | null,
  scope: ReturnType<SourceCode["getScope"]>,
  source: SourceCode,
): CorsMessageId | null {
  const callbackParam = stableParameterBinding(fn.params[1], scope);
  const call = callbackParam === null ? null : singleCallExpression(fn);
  if (call === null || call.optional || call.arguments.length !== 2 ||
    call.arguments.some(argument => argument.type === "SpreadElement")) return null;
  const callee = unwrapExpression(call.callee);
  if (callee.type !== "Identifier" || findVariable(source.getScope(callee), callee.name) !== callbackParam) return null;
  const [errorArg, allowArg] = call.arguments;
  if (errorArg === undefined || allowArg === undefined || !isNullOrUndefined(errorArg, source)) return null;
  const value = resolveConstValue(allowArg, source, new Set(), 0);
  if (staticString(value) === "*") return "corsWildcardWithCredentials";
  if (isBooleanTrue(value) || isOriginReflectionExpression(value, originParam, source)) {
    return "corsReflectsOriginWithCredentials";
  }
  return null;
}

function isOriginReflectionExpression(node: Node, originParam: Variable | null, source: SourceCode): boolean {
  if (originParam === null) return false;
  const value = unwrapExpression(node);
  if (matchesBinding(value, originParam, source)) return true;
  if (value.type === "LogicalExpression" && (value.operator === "||" || value.operator === "??")) {
    return matchesBinding(value.left, originParam, source) &&
      (staticString(value.right) === "*" || matchesBinding(value.right, originParam, source));
  }
  return value.type === "ConditionalExpression" &&
    matchesBinding(value.test, originParam, source) &&
    matchesBinding(value.consequent, originParam, source) &&
    staticString(value.alternate) === "*";
}

function matchesBinding(node: Node, target: Variable, source: SourceCode): boolean {
  const value = unwrapExpression(node);
  return value.type === "Identifier" && findVariable(source.getScope(value), value.name) === target;
}

function stableParameterBinding(
  param: ESTree.ParamPattern | undefined,
  scope: ReturnType<SourceCode["getScope"]>,
): Variable | null {
  if (param?.type !== "Identifier") return null;
  const variable = findVariable(scope, param.name);
  return variable !== null && stableValueBinding(variable) ? variable : null;
}

function singleReturnExpression(fn: ESTree.Function | ESTree.ArrowFunctionExpression): Node | null {
  if (fn.body === null) return null;
  if (fn.body.type !== "BlockStatement") return fn.body;
  if (fn.body.body.length !== 1) return null;
  const [only] = fn.body.body;
  return only?.type === "ReturnStatement" && only.argument !== null ? only.argument : null;
}

function singleCallExpression(fn: ESTree.Function | ESTree.ArrowFunctionExpression): ESTree.CallExpression | null {
  if (fn.body === null) return null;
  if (fn.body.type !== "BlockStatement") {
    const value = unwrapExpression(fn.body);
    return value.type === "CallExpression" ? value : null;
  }
  if (fn.body.body.length !== 1) return null;
  const [only] = fn.body.body;
  if (only?.type === "ExpressionStatement") {
    const value = unwrapExpression(only.expression);
    return value.type === "CallExpression" ? value : null;
  }
  if (only?.type === "ReturnStatement" && only.argument !== null) {
    const value = unwrapExpression(only.argument);
    return value.type === "CallExpression" ? value : null;
  }
  return null;
}

function arrayReflectsAnyOrigin(
  array: ESTree.ArrayExpression,
  source: SourceCode,
  seen: Set<Variable>,
  depth: number,
): boolean {
  if (depth >= MAX_RESOLVE_DEPTH) return false;
  return array.elements.some(element => {
    if (element === null) return false;
    if (element.type === "SpreadElement") {
      const spread = resolveConstValue(element.argument, source, new Set(seen), depth + 1);
      return spread.type === "ArrayExpression" && arrayReflectsAnyOrigin(spread, source, new Set(seen), depth + 1);
    }
    const item = resolveConstValue(element, source, new Set(seen), depth + 1);
    return isBooleanTrue(item) || isUniversalOriginRegex(item, source);
  });
}

function isUniversalOriginRegex(node: Node, source: SourceCode): boolean {
  const value = unwrapExpression(node);
  if (value.type === "Literal" && "regex" in value && value.regex !== undefined) {
    return UNIVERSAL_ORIGIN_REGEXES.has(value.regex.pattern);
  }
  if ((value.type !== "NewExpression" && value.type !== "CallExpression") ||
    (value.type === "CallExpression" && value.optional) ||
    value.arguments.length < 1 || value.arguments.length > 2) return false;
  const callee = unwrapExpression(value.callee);
  if (callee.type !== "Identifier" || callee.name !== "RegExp" ||
    findVariable(source.getScope(callee), "RegExp")?.defs.length) return false;
  const patternArg = value.arguments[0];
  if (patternArg === undefined || patternArg.type === "SpreadElement") return false;
  const pattern = staticString(resolveConstValue(patternArg, source, new Set(), 0));
  return pattern !== null && UNIVERSAL_ORIGIN_REGEXES.has(pattern);
}

function isBooleanTrue(node: Node): boolean {
  return node.type === "Literal" && node.value === true;
}

function isUndefinedValue(node: Node, source: SourceCode): boolean {
  const value = unwrapExpression(node);
  if (value.type === "UnaryExpression" && value.operator === "void") return true;
  return value.type === "Identifier" && value.name === "undefined" &&
    !findVariable(source.getScope(value), "undefined")?.defs.length;
}

function isNullOrUndefined(node: Node, source: SourceCode): boolean {
  const value = unwrapExpression(node);
  return (value.type === "Literal" && value.raw === "null") || isUndefinedValue(value, source);
}

function resolveConstValue(node: Node, source: SourceCode, seen: Set<Variable>, depth: number): Node {
  let current = unwrapExpression(node);
  let remaining = MAX_RESOLVE_DEPTH - depth;
  while (current.type === "Identifier" && remaining > 0) {
    const variable = findVariable(source.getScope(current), current.name);
    if (variable === null || seen.has(variable) || variable.defs.length !== 1) return current;
    const [definition] = variable.defs;
    if (definition?.type === "FunctionName" && stableValueBinding(variable)) return definition.node;
    if (definition?.type !== "Variable") return current;
    const declarator = definition.node;
    if (declarator.type !== "VariableDeclarator" || declarator.id.type !== "Identifier" ||
      !isConstDeclaration(parentOf(declarator)) ||
      declarator.init === null || isBindingMutated(variable)) return current;
    seen.add(variable);
    current = unwrapExpression(declarator.init);
    remaining -= 1;
  }
  return current;
}

function isBindingMutated(variable: Variable): boolean {
  return variable.references.some(reference => {
    if (reference.isWrite() && reference.init !== true) return true;
    const refNode = outerExpression(reference.identifier);
    const parent = parentOf(refNode);
    return isMemberMutation(parent, refNode) || isMutatingBuiltinCall(parent, refNode);
  });
}

function isMemberMutation(parent: Node | null, refNode: Node): boolean {
  if (parent?.type !== "MemberExpression" || parent.object !== refNode) return false;
  if (writtenMember(parent)) return true;
  let current: Node = outerExpression(parent);
  let next = parentOf(current);
  while (next?.type === "MemberExpression" && next.object === current) {
    if (writtenMember(next)) return true;
    current = outerExpression(next);
    next = parentOf(current);
  }
  if (next?.type !== "CallExpression" || next.callee !== current) return false;
  const member = unwrapExpression(current);
  const method = member.type === "MemberExpression" ? getPropertyName(member) : null;
  return method !== null && MUTATING_ARRAY_METHODS.has(method);
}

function isMutatingBuiltinCall(parent: Node | null, refNode: Node): boolean {
  if (parent?.type !== "CallExpression" || parent.arguments[0] !== refNode) return false;
  const callee = unwrapExpression(parent.callee);
  if (callee.type !== "MemberExpression" || callee.object.type !== "Identifier") return false;
  const method = getPropertyName(callee);
  if (method === null) return false;
  return (callee.object.name === "Object" && OBJECT_MUTATORS.has(method)) ||
    (callee.object.name === "Reflect" && REFLECT_MUTATORS.has(method));
}

function resolveCorsOptionsObject(
  node: Node,
  source: SourceCode,
  seen: Set<Variable>,
  depth: number,
): ResolvedOptions | null {
  if (depth >= MAX_RESOLVE_DEPTH) return null;
  const value = resolveConstValue(node, source, seen, depth);
  if (value.type !== "ObjectExpression") return null;
  const entries = new Map<string, Node>();
  let complete = true;
  for (const entry of value.properties) {
    if (entry.type === "SpreadElement") {
      complete = applyCorsSpread(entry.argument, entries, source, seen, depth, complete);
      continue;
    }
    if (!applyCorsProperty(entry, entries)) return null;
  }
  return { entries, complete };
}

function applyCorsSpread(
  argument: Node,
  entries: Map<string, Node>,
  source: SourceCode,
  seen: Set<Variable>,
  depth: number,
  complete: boolean,
): boolean {
  const spread = resolveCorsOptionsObject(argument, source, new Set(seen), depth + 1);
  if (spread === null) {
    entries.clear();
    return false;
  }
  if (!spread.complete) {
    entries.clear();
    complete = false;
  }
  for (const [key, propValue] of spread.entries) entries.set(key, propValue);
  return complete;
}

function applyCorsProperty(entry: ObjectPropertyNode, entries: Map<string, Node>): boolean {
  if (entry.kind !== "init") return false;
  const key = entry.computed ? staticString(entry.key) : getPropertyName(entry);
  if (key === null || (entry.method && key !== "origin")) return false;
  if (key === "__proto__" && !entry.computed) {
    const proto = unwrapExpression(entry.value);
    return proto.type === "Literal" && proto.value === null;
  }
  entries.set(key, unwrapExpression(entry.value));
  return true;
}

function appendValue(previous: string | null | undefined, value: string | null): string | null | undefined {
  if (previous === undefined) return undefined;
  return previous === null ? value : previous + ", " + value;
}

function headerValue(node: Node | undefined): string | null {
  const text = staticString(node) ?? scalarLiteralText(node);
  return text === null ? null : text.replace(HEADER_WHITESPACE_RE, "");
}

function scalarLiteralText(node: Node | undefined): string | null {
  const value = node === undefined ? undefined : unwrapExpression(node);
  return value?.type === "Literal" && SCALAR_HEADER_VALUE_TYPES.has(typeof value.value) ? String(value.value) : null;
}

function effectiveProperties(node: ESTree.ObjectExpression): ReadonlyMap<string, ObjectPropertyNode> | null {
  const properties = new Map<string, ObjectPropertyNode>();
  for (const entry of node.properties) {
    const entries = propertyEntries(entry);
    if (entries === null) return null;
    for (const [key, property] of entries) properties.set(key, property);
  }
  return properties;
}

function propertyEntries(entry: ESTree.ObjectPropertyKind): Iterable<readonly [string, ObjectPropertyNode]> | null {
  if (entry.type === "SpreadElement") {
    const value = unwrapExpression(entry.argument);
    return value.type === "ObjectExpression" ? effectiveProperties(value) : null;
  }
  if (entry.kind !== "init" || entry.method) return null;
  const key = entry.computed ? staticString(entry.key) : getPropertyName(entry);
  if (key === null) return null;
  if (key === "__proto__" && !entry.computed) {
    const value = unwrapExpression(entry.value);
    return value.type === "Literal" && value.value === null ? [] : null;
  }
  return [[key, entry]];
}

const SPREAD_PATH_TYPES: ReadonlySet<string> = new Set(["Property", "ObjectExpression", "ConditionalExpression", "LogicalExpression",
  "SequenceExpression", "TSAsExpression", "TSSatisfiesExpression", "TSNonNullExpression", "TSTypeAssertion"]);

function spreadOnly(node: ESTree.ObjectExpression): boolean {
  let current: Node = outerExpression(node);
  let parent = parentOf(current);
  while (parent !== null) {
    if (parent.type === "SpreadElement") return parentOf(parent)?.type === "ObjectExpression";
    if (!SPREAD_PATH_TYPES.has(parent.type)) return false;
    current = parent;
    parent = parentOf(current);
  }
  return false;
}
