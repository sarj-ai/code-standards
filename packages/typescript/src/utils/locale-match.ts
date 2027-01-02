/**
 * @fileoverview locale-match — resolve whether a locale argument can evaluate to a matching BCP 47 tag.
 */

import { type ESTree, type Identifier, type Node, type SourceCode, type TsVariable, tsVariable } from "../types.js";
import { outerExpression, parentOf, unwrapExpression, variablesIn } from "./ast.js";
import { ARRAY_MUTATORS } from "./built-in-names.js";
import { isGlobalName } from "./intl.js";
import { stableConstInitializer, stableFunction, stableValueBinding, writtenMember } from "./stable-value-binding.js";
import { findVariable, getPropertyName, staticString, staticValue } from "./static-string.js";

const NON_NEGATIVE_INT_STRING = /^(?:0|[1-9]\d*)$/u;
export const LOCALE_METHODS: ReadonlySet<string> = new Set(["toLocaleString", "toLocaleDateString", "toLocaleTimeString"]);
const READONLY_OBJECT_METHODS: ReadonlySet<string> = new Set([
  "entries", "freeze", "getOwnPropertyDescriptor", "getOwnPropertyDescriptors",
  "getOwnPropertyNames", "getOwnPropertySymbols", "getPrototypeOf", "hasOwn", "isFrozen", "isSealed", "keys", "values",
]);
const OBJECT: ReadonlySet<string> = new Set(["Object"]);
const UNDEFINED: ReadonlySet<string> = new Set(["undefined"]);
const EMPTY_BINDINGS: ReadonlyMap<TsVariable, StaticPrimitive> = new Map();

type TypeVerdict = "never" | "sometimes" | "always";
type LookupVerdict = "match" | "safe" | "missing";
type StatementVerdict = "match" | "safe" | "fallthrough";
type ArgClassification = "dynamic" | "static" | "bail";
type HelperFunction = ESTree.Function | ESTree.ArrowFunctionExpression;
type StaticPrimitive = string | boolean | number;

export interface LocaleMatchOptions {
  readonly followHelpers?: boolean;
}

interface MatchContext {
  readonly source: SourceCode;
  readonly pattern: RegExp;
  readonly callSite: Node;
  readonly followHelpers: boolean;
  readonly seen: Set<Node>;
}

interface BoundHelperEnv {
  readonly bindings: ReadonlyMap<TsVariable, StaticPrimitive>;
  readonly unboundParams: ReadonlySet<TsVariable>;
}

export function localeMatchesPattern(
  source: SourceCode,
  locale: Node,
  callSite: Node,
  pattern: RegExp,
  options?: LocaleMatchOptions,
): boolean {
  const ctx: MatchContext = {
    source,
    pattern,
    callSite,
    followHelpers: options?.followHelpers === true,
    seen: new Set(),
  };
  return canMatchLocale(ctx, locale);
}

export function constantValue(source: SourceCode, node: Node): Node {
  let value = unwrapExpression(node);
  for (let depth = 0; depth < 8; depth += 1) {
    if (value.type === "Identifier") {
      const initial = stableConstInitializer(source, value);
      if (initial === null) return value;
      value = unwrapExpression(initial.value);
      continue;
    }
    const frozen = frozenArgument(source, value);
    if (frozen !== null) {
      value = frozen;
      continue;
    }
    return value;
  }
  return value;
}

export function isCollectionMutated(source: SourceCode, object: Node, ignoreCall?: Node): boolean {
  let current = unwrapExpression(object);
  for (let depth = 0; depth < 8; depth += 1) {
    if (current.type === "Identifier") {
      const variable = findVariable(source.getScope(current), current.name);
      if (variable !== null && variableMutated(source, variable, new Set(), ignoreCall)) return true;
      const initial = stableConstInitializer(source, current);
      if (initial === null) return false;
      current = unwrapExpression(initial.value);
      continue;
    }
    if (frozenArgument(source, current) !== null) return false;
    return false;
  }
  return false;
}

export function isNarrowedBefore(callSite: Node, variable: TsVariable): boolean {
  const ranges = narrowingTestRanges(callSite, variable.scope.block);
  if (ranges.length === 0) return false;
  return variable.references.some(({ identifier }) =>
    ranges.some(([start, end]) => identifier.range[0] >= start && identifier.range[1] <= end));
}

function variableMutated(source: SourceCode, variable: TsVariable, seen: Set<TsVariable>, ignoreCall?: Node): boolean {
  if (seen.has(variable)) return false;
  seen.add(variable);
  return variable.references.some((reference) =>
    reference.init !== true && referenceMutatesCollection(source, outerExpression(reference.identifier), seen, ignoreCall));
}

function referenceMutatesCollection(source: SourceCode, use: Node, seen: Set<TsVariable>, ignoreCall?: Node): boolean {
  const parent = parentOf(use);
  if (parent === null) return false;
  if (parent.type === "MemberExpression" && parent.object === use) {
    if (writtenMember(parent)) return true;
    const grandParent = parentOf(outerExpression(parent));
    const method = getPropertyName(parent);
    return grandParent?.type === "CallExpression" && grandParent.callee === outerExpression(parent) && method !== null && ARRAY_MUTATORS.has(method);
  }
  if (parent.type === "VariableDeclarator" && parent.init === use && parent.id.type === "Identifier") {
    const aliasVar = findVariable(source.getScope(parent.id), parent.id.name);
    return aliasVar !== null && variableMutated(source, aliasVar, seen, ignoreCall);
  }
  if (parent.type === "CallExpression" && parent.arguments[0] === use && parent !== ignoreCall) {
    return !isReadonlyObjectCall(source, parent);
  }
  return false;
}

function canMatchLocale(ctx: MatchContext, locale: Node): boolean {
  const raw = unwrapExpression(locale);
  const initial = raw.type === "Identifier" ? stableConstInitializer(ctx.source, raw) : null;
  if (raw.type === "Identifier" && initial !== null && isIdentifierNarrowed(ctx.source, raw, ctx.callSite)) return false;
  const value = constantValue(ctx.source, raw);
  if (ctx.seen.has(value) || (value.type === "ArrayExpression" && isCollectionMutated(ctx.source, raw, ctx.callSite))) return false;
  ctx.seen.add(value);
  try {
    return evaluateLocaleValue(ctx, value);
  } finally {
    ctx.seen.delete(value);
  }
}

function evaluateLocaleValue(ctx: MatchContext, value: Node): boolean {
  if (value.type === "ConditionalExpression") return canMatchLocale(ctx, value.consequent) || canMatchLocale(ctx, value.alternate);
  if (value.type === "LogicalExpression") {
    return value.operator === "&&"
      ? canMatchLocale(ctx, value.right)
      : canMatchLocale(ctx, value.left) || canMatchLocale(ctx, value.right);
  }
  if (value.type === "ArrayExpression") {
    const [first] = value.elements;
    return first != null && first.type !== "SpreadElement" && canMatchLocale(ctx, first);
  }
  if (value.type === "MemberExpression") return memberCanMatch(ctx, value);
  if (value.type === "Identifier") return typedBindingCanMatch(ctx, value);
  if (value.type === "CallExpression" && ctx.followHelpers) return helperCallCanMatch(ctx, value);
  return ctx.pattern.test(staticString(value) ?? "");
}

function helperCallCanMatch(ctx: MatchContext, call: ESTree.CallExpression): boolean {
  const callee = unwrapExpression(call.callee);
  if (callee.type !== "Identifier") return false;
  const fn = stableFunction(ctx.source, callee);
  if (fn === null || ctx.seen.has(fn)) return false;
  const argCheck = classifyHelperArguments(ctx.source, fn, call, ctx.callSite);
  if (argCheck === "bail") return false;
  ctx.seen.add(fn);
  try {
    return argCheck === "static"
      ? helperStaticCallCanMatch(ctx, fn, call)
      : collectReturnExpressions(fn).some((expr) => canMatchLocale({ ...ctx, callSite: expr }, expr));
  } finally {
    ctx.seen.delete(fn);
  }
}

function classifyHelperArguments(
  source: SourceCode,
  fn: HelperFunction,
  call: ESTree.CallExpression,
  callSite: Node,
): ArgClassification {
  if (hasUnsupportedParams(source, fn)) return "bail";
  let hasStatic = false;
  for (let index = 0; index < Math.max(fn.params.length, call.arguments.length); index += 1) {
    const state = classifyParamArgument(source, fn.params[index], call.arguments[index], callSite);
    if (state === "bail") return "bail";
    if (state === "static") hasStatic = true;
  }
  return hasStatic ? "static" : "dynamic";
}

function hasUnsupportedParams(source: SourceCode, fn: HelperFunction): boolean {
  for (const param of fn.params) {
    const id = paramBindingIdentifier(param);
    const variable = id === null ? null : parameterVariable(source, fn, id);
    if (variable === null || !stableValueBinding(variable)) return true;
  }
  return false;
}

function parameterVariable(source: SourceCode, fn: HelperFunction, id: Identifier): TsVariable | null {
  return source.getDeclaredVariables(fn).map(tsVariable).find((variable) => variable.defs.some((def) => def.name === id)) ?? null;
}

function classifyParamArgument(
  source: SourceCode,
  param: ESTree.ParamPattern | undefined,
  arg: ESTree.Argument | undefined,
  callSite: Node,
): ArgClassification {
  if (arg === undefined || (arg.type !== "SpreadElement" && isGlobalName(source, unwrapExpression(arg), UNDEFINED))) {
    if (param === undefined) return "dynamic";
    return param.type === "AssignmentPattern" ? "static" : "bail";
  }
  return classifySingleArgument(source, arg, callSite);
}

function classifySingleArgument(source: SourceCode, arg: ESTree.Argument, callSite: Node): ArgClassification {
  if (arg.type === "SpreadElement") return "bail";
  const unwrapped = unwrapExpression(arg);
  if (variablesIn(unwrapped, source).some((ident) => isIdentifierNarrowed(source, ident, callSite))) return "bail";
  const resolved = constantValue(source, unwrapped);
  if (resolved.type === "ObjectExpression" || resolved.type === "ArrayExpression" ||
    (resolved.type === "Literal" && resolved.value === null)) return "bail";
  if (resolveStaticPrimitive(source, unwrapped, EMPTY_BINDINGS) !== null) return "static";
  return unwrapped.type === "Identifier" || unwrapped.type === "MemberExpression" ? "dynamic" : "bail";
}

function helperStaticCallCanMatch(ctx: MatchContext, fn: HelperFunction, call: ESTree.CallExpression): boolean {
  if (fn.body === null) return false;
  const env = buildBoundHelperEnv(ctx.source, fn, call);
  if (env === null) return false;
  if (fn.body.type !== "BlockStatement") return evalBoundReturn(ctx, fn.body, env);
  return evalBoundStatements(ctx, fn.body.body, env) === "match";
}

function buildBoundHelperEnv(source: SourceCode, fn: HelperFunction, call: ESTree.CallExpression): BoundHelperEnv | null {
  const bindings = new Map<TsVariable, StaticPrimitive>();
  const unboundParams = new Set<TsVariable>();
  for (let index = 0; index < fn.params.length; index += 1) {
    if (!bindHelperParam(source, fn, fn.params[index], call.arguments[index], bindings, unboundParams)) return null;
  }
  return { bindings, unboundParams };
}

function bindHelperParam(
  source: SourceCode,
  fn: HelperFunction,
  param: ESTree.ParamPattern | undefined,
  arg: ESTree.Argument | undefined,
  bindings: Map<TsVariable, StaticPrimitive>,
  unboundParams: Set<TsVariable>,
): boolean {
  const id = param === undefined ? null : paramBindingIdentifier(param);
  const variable = id === null ? null : parameterVariable(source, fn, id);
  if (param === undefined || variable === null) return false;
  if (isOmittedArgument(source, arg)) {
    if (param.type !== "AssignmentPattern") return false;
    const defaultVal = resolveStaticPrimitive(source, param.right, bindings);
    if (defaultVal === null) return false;
    bindings.set(variable, defaultVal);
    return true;
  }
  const argVal = arg === undefined || arg.type === "SpreadElement" ? null : resolveStaticPrimitive(source, arg, EMPTY_BINDINGS);
  if (argVal !== null) bindings.set(variable, argVal);
  else unboundParams.add(variable);
  return true;
}

function isOmittedArgument(source: SourceCode, arg: ESTree.Argument | undefined): boolean {
  return arg === undefined || (arg.type !== "SpreadElement" && isGlobalName(source, unwrapExpression(arg), UNDEFINED));
}

function paramBindingIdentifier(param: ESTree.ParamPattern): Identifier | null {
  if (param.type === "Identifier") return param;
  return param.type === "AssignmentPattern" && param.left.type === "Identifier" ? param.left : null;
}

function evalBoundStatements(ctx: MatchContext, statements: readonly ESTree.Statement[], env: BoundHelperEnv): StatementVerdict {
  for (const statement of statements) {
    const verdict = evalBoundStatement(ctx, statement, env);
    if (verdict !== "fallthrough") return verdict;
  }
  return "fallthrough";
}

function evalBoundStatement(ctx: MatchContext, statement: ESTree.Statement, env: BoundHelperEnv): StatementVerdict {
  if (statement.type === "EmptyStatement" || statement.type === "VariableDeclaration") return "fallthrough";
  if (statement.type === "ReturnStatement") {
    return statement.argument !== null && evalBoundReturn(ctx, statement.argument, env) ? "match" : "safe";
  }
  if (statement.type === "BlockStatement") return evalBoundStatements(ctx, statement.body, env);
  if (statement.type !== "IfStatement") return "safe";
  return evalBoundIf(ctx, statement, env);
}

function evalBoundIf(ctx: MatchContext, statement: ESTree.IfStatement, env: BoundHelperEnv): StatementVerdict {
  const branch = evalSimpleTest(ctx.source, statement.test, env.bindings);
  if (branch === null) return evalUnboundBranchIf(ctx, statement, env);
  const chosen = branch ? statement.consequent : statement.alternate;
  return chosen === null ? "fallthrough" : evalBoundStatement(ctx, chosen, env);
}

function evalUnboundBranchIf(ctx: MatchContext, statement: ESTree.IfStatement, env: BoundHelperEnv): StatementVerdict {
  if (!dependsOnlyOnUnboundParams(ctx.source, statement.test, env)) return "safe";
  const thenVerdict = evalBoundStatement(ctx, statement.consequent, env);
  if (thenVerdict === "match") return "match";
  const elseVerdict = statement.alternate === null ? "fallthrough" : evalBoundStatement(ctx, statement.alternate, env);
  if (elseVerdict === "match") return "match";
  return thenVerdict === "safe" && elseVerdict === "safe" ? "safe" : "fallthrough";
}

function evalBoundReturn(ctx: MatchContext, expr: Node, env: BoundHelperEnv): boolean {
  const value = constantValue(ctx.source, expr);
  if (value.type === "ConditionalExpression") {
    const branch = evalSimpleTest(ctx.source, value.test, env.bindings);
    if (branch === true) return evalBoundReturn(ctx, value.consequent, env);
    if (branch === false) return evalBoundReturn(ctx, value.alternate, env);
    return dependsOnlyOnUnboundParams(ctx.source, value.test, env) &&
      (evalBoundReturn(ctx, value.consequent, env) || evalBoundReturn(ctx, value.alternate, env));
  }
  if (value.type === "MemberExpression" && value.computed) return evalBoundMember(ctx, value, env);
  return ctx.pattern.test(staticString(value) ?? "");
}

function evalBoundMember(ctx: MatchContext, member: ESTree.MemberExpression, env: BoundHelperEnv): boolean {
  const obj = constantValue(ctx.source, member.object);
  if (obj.type !== "ObjectExpression" || isCollectionMutated(ctx.source, member.object)) return false;
  const prop = unwrapExpression(member.property);
  if (prop.type !== "Identifier") return false;
  const variable = findVariable(ctx.source.getScope(prop), prop.name);
  if (variable === null) return false;
  const innerCtx: MatchContext = { ...ctx, callSite: member };
  const bound = env.bindings.get(variable);
  if (bound !== undefined) return namedObjectPropertyCanMatch(innerCtx, obj, String(bound)) === "match";
  return env.unboundParams.has(variable) && !isNarrowedBefore(member, variable) &&
    anyObjectPropertyCanMatch(innerCtx, obj, new Set()) === "match";
}

function dependsOnlyOnUnboundParams(source: SourceCode, expr: Node, env: BoundHelperEnv): boolean {
  const idents = variablesIn(expr, source);
  if (idents.length === 0) return false;
  return idents.every((ident) => {
    const variable = findVariable(source.getScope(ident), ident.name);
    return variable !== null && env.unboundParams.has(variable);
  });
}

function evalSimpleTest(source: SourceCode, test: Node, bindings: ReadonlyMap<TsVariable, StaticPrimitive>): boolean | null {
  const node = unwrapExpression(test);
  if (node.type === "Identifier") {
    const val = resolveStaticPrimitive(source, node, bindings);
    return typeof val === "boolean" ? val : null;
  }
  if (node.type === "UnaryExpression" && node.operator === "!") {
    const inner = evalSimpleTest(source, node.argument, bindings);
    return inner === null ? null : !inner;
  }
  return node.type === "BinaryExpression" ? evalEqualityTest(source, node, bindings) : null;
}

function evalEqualityTest(
  source: SourceCode,
  node: ESTree.BinaryExpression | ESTree.PrivateInExpression,
  bindings: ReadonlyMap<TsVariable, StaticPrimitive>,
): boolean | null {
  const isEqual = node.operator === "===" || node.operator === "==";
  const isNotEqual = node.operator === "!==" || node.operator === "!=";
  if (!isEqual && !isNotEqual) return null;
  const left = resolveStaticPrimitive(source, node.left, bindings);
  const right = resolveStaticPrimitive(source, node.right, bindings);
  const loose = node.operator === "==" || node.operator === "!=";
  if (left === null || right === null || (loose && typeof left !== typeof right)) return null;
  return isEqual ? left === right : left !== right;
}

function resolveStaticPrimitive(
  source: SourceCode,
  node: Node,
  bindings: ReadonlyMap<TsVariable, StaticPrimitive>,
): StaticPrimitive | null {
  const unwrapped = unwrapExpression(node);
  if (unwrapped.type === "Identifier") {
    const variable = findVariable(source.getScope(unwrapped), unwrapped.name);
    const bound = variable === null ? undefined : bindings.get(variable);
    if (bound !== undefined) return bound;
    const paramLit = singleLiteralParameterValue(source, variable);
    if (paramLit !== null) return paramLit;
  }
  const resolved = constantValue(source, unwrapped);
  const folded = staticValue(resolved)?.value;
  if (typeof folded === "string" || typeof folded === "boolean" || typeof folded === "number") return folded;
  if (resolved.type === "UnaryExpression" || resolved.type === "BinaryExpression") {
    return evalSimpleTest(source, resolved, bindings);
  }
  return null;
}

function singleLiteralParameterValue(source: SourceCode, variable: TsVariable | null): StaticPrimitive | null {
  if (variable === null || variable.defs.length !== 1 || !stableValueBinding(variable)) return null;
  const [definition] = variable.defs;
  if (definition?.type !== "Parameter" || definition.name.type !== "Identifier") return null;
  const typeNode = definition.name.typeAnnotation?.typeAnnotation ?? null;
  return typeNode === null ? null : extractSingleLiteralType(source, typeNode, new Set());
}

function extractSingleLiteralType(source: SourceCode, typeNode: Node, seenTypes: Set<string>): StaticPrimitive | null {
  if (typeNode.type === "TSParenthesizedType") return extractSingleLiteralType(source, typeNode.typeAnnotation, seenTypes);
  if (typeNode.type === "TSLiteralType" && typeNode.literal.type === "Literal") {
    const val = typeNode.literal.value;
    return typeof val === "string" || typeof val === "boolean" || typeof val === "number" ? val : null;
  }
  if (typeNode.type !== "TSTypeReference" || typeNode.typeName.type !== "Identifier") return null;
  const aliasName = typeNode.typeName.name;
  if (seenTypes.has(aliasName)) return null;
  const alias = resolveScopedTypeAlias(source, typeNode, aliasName);
  if (alias === null) return null;
  seenTypes.add(aliasName);
  try {
    return extractSingleLiteralType(source, alias.typeAnnotation, seenTypes);
  } finally {
    seenTypes.delete(aliasName);
  }
}

function collectReturnExpressions(fn: HelperFunction): Node[] {
  if (fn.body === null) return [];
  if (fn.body.type !== "BlockStatement") return [fn.body];
  const returns: Node[] = [];
  collectReturnsInStatements(fn.body.body, returns);
  return returns;
}

function collectReturnsInStatements(statements: readonly ESTree.Statement[], out: Node[]): void {
  for (const statement of statements) {
    if (statement.type === "ReturnStatement") {
      if (statement.argument !== null) out.push(statement.argument);
      continue;
    }
    if (statement.type === "BlockStatement") {
      collectReturnsInStatements(statement.body, out);
    } else if (statement.type === "IfStatement") {
      collectReturnsInStatements([statement.consequent], out);
      if (statement.alternate !== null) collectReturnsInStatements([statement.alternate], out);
    } else if (statement.type === "SwitchStatement") {
      for (const switchCase of statement.cases) collectReturnsInStatements(switchCase.consequent, out);
    }
  }
}

function memberCanMatch(ctx: MatchContext, member: ESTree.MemberExpression): boolean {
  const object = constantValue(ctx.source, member.object);
  if (isCollectionMutated(ctx.source, member.object)) return false;
  if (object.type === "ObjectExpression") {
    const key = member.computed
      ? staticObjectKey(constantValue(ctx.source, member.property))
      : (member.property.type === "Identifier" ? member.property.name : null);
    if (key !== null) return namedObjectPropertyCanMatch(ctx, object, key) === "match";
    if (isDynamicKeyNarrowed(ctx.source, member.property, ctx.callSite)) return false;
    return anyObjectPropertyCanMatch(ctx, object, new Set()) === "match";
  }
  if (object.type === "ArrayExpression" && member.computed) return arrayElementCanMatch(ctx, object, member.property);
  return false;
}

function namedObjectPropertyCanMatch(ctx: MatchContext, object: ESTree.ObjectExpression, key: string): LookupVerdict {
  for (let index = object.properties.length - 1; index >= 0; index -= 1) {
    const property = object.properties[index];
    if (property === undefined) continue;
    if (property.type === "Property") {
      const name = getPropertyName(property);
      if (name === null) return "safe";
      if (name === key) return canMatchLocale(ctx, property.value) ? "match" : "safe";
      continue;
    }
    const spread = staticSpreadObject(ctx.source, property.argument);
    if (spread === null) return "safe";
    const verdict = namedObjectPropertyCanMatch(ctx, spread, key);
    if (verdict !== "missing") return verdict;
  }
  return "missing";
}

function anyObjectPropertyCanMatch(ctx: MatchContext, object: ESTree.ObjectExpression, shadowed: Set<string>): LookupVerdict {
  for (let index = object.properties.length - 1; index >= 0; index -= 1) {
    const property = object.properties[index];
    if (property === undefined) continue;
    if (property.type === "SpreadElement") {
      const spread = staticSpreadObject(ctx.source, property.argument);
      if (spread === null) return "safe";
      const verdict = anyObjectPropertyCanMatch(ctx, spread, shadowed);
      if (verdict !== "missing") return verdict;
      continue;
    }
    const name = getPropertyName(property);
    if (name === null) return "safe";
    if (shadowed.has(name)) continue;
    shadowed.add(name);
    if (canMatchLocale(ctx, property.value)) return "match";
  }
  return "missing";
}

function staticSpreadObject(source: SourceCode, argument: Node): ESTree.ObjectExpression | null {
  const spread = constantValue(source, argument);
  return spread.type === "ObjectExpression" && !isCollectionMutated(source, argument) ? spread : null;
}

function arrayElementCanMatch(ctx: MatchContext, array: ESTree.ArrayExpression, property: Node): boolean {
  const index = staticArrayIndex(constantValue(ctx.source, property));
  if (index !== null) {
    const hasSpreadBefore = array.elements.slice(0, index + 1).some((element) => element?.type === "SpreadElement");
    if (hasSpreadBefore) return false;
    const element = array.elements[index];
    return element != null && element.type !== "SpreadElement" && canMatchLocale(ctx, element);
  }
  if (isDynamicKeyNarrowed(ctx.source, property, ctx.callSite)) return false;
  return array.elements.some((element) => element != null && element.type !== "SpreadElement" && canMatchLocale(ctx, element));
}

function typedBindingCanMatch(ctx: MatchContext, identifier: Identifier): boolean {
  const variable = findVariable(ctx.source.getScope(identifier), identifier.name);
  if (variable === null || variable.defs.length !== 1 || !stableValueBinding(variable)) return false;
  const [definition] = variable.defs;
  if (definition === undefined || definition.name.type !== "Identifier") return false;
  if (definition.type === "Variable" && definition.node.type === "VariableDeclarator" && definition.node.init !== null) {
    return !isNarrowedBefore(ctx.callSite, variable) && canMatchLocale(ctx, definition.node.init);
  }
  if (definition.type !== "Parameter") return false;
  const typeNode = definition.name.typeAnnotation?.typeAnnotation ?? null;
  if (typeNode !== null) {
    const verdict = localeTypeVerdict(ctx.source, typeNode, ctx.pattern, new Set());
    if (verdict === "always") return true;
    if (verdict === "sometimes") return !isNarrowedBefore(ctx.callSite, variable);
  }
  const parent = parentOf(definition.name);
  if (parent?.type === "AssignmentPattern" && parent.left === definition.name && !isNarrowedBefore(ctx.callSite, variable)) {
    return canMatchLocale(ctx, parent.right);
  }
  return false;
}

function localeTypeVerdict(source: SourceCode, typeNode: Node, pattern: RegExp, seenTypes: Set<string>): TypeVerdict {
  if (typeNode.type === "TSParenthesizedType") return localeTypeVerdict(source, typeNode.typeAnnotation, pattern, seenTypes);
  if (typeNode.type === "TSLiteralType") {
    const text = typeNode.literal.type === "Literal" && typeof typeNode.literal.value === "string" ? typeNode.literal.value : "";
    return pattern.test(text) ? "always" : "never";
  }
  if (typeNode.type === "TSUnionType") {
    const verdicts = typeNode.types.map((member) => localeTypeVerdict(source, member, pattern, seenTypes));
    if (verdicts.length > 0 && verdicts.every((verdict) => verdict === "always")) return "always";
    return verdicts.some((verdict) => verdict !== "never") ? "sometimes" : "never";
  }
  if (typeNode.type === "TSTypeReference" && typeNode.typeName.type === "Identifier") {
    const aliasName = typeNode.typeName.name;
    if (seenTypes.has(aliasName)) return "never";
    const alias = resolveScopedTypeAlias(source, typeNode, aliasName);
    if (alias === null) return "never";
    seenTypes.add(aliasName);
    try {
      return localeTypeVerdict(source, alias.typeAnnotation, pattern, seenTypes);
    } finally {
      seenTypes.delete(aliasName);
    }
  }
  return "never";
}

function resolveScopedTypeAlias(source: SourceCode, fromNode: Node, name: string): ESTree.TSTypeAliasDeclaration | null {
  for (let current: Node | null = fromNode; current !== null; current = parentOf(current)) {
    if (declaresTypeParameter(current, name)) return null;
    if (current.type === "BlockStatement") {
      const local = findTypeAliasInStatements(current.body, name);
      if (local !== null) return local;
    }
  }
  return findTypeAliasInStatements(source.ast.body, name);
}

function declaresTypeParameter(node: Node, name: string): boolean {
  if (node.type !== "FunctionDeclaration" && node.type !== "FunctionExpression" &&
    node.type !== "ArrowFunctionExpression" && node.type !== "ClassDeclaration" &&
    node.type !== "ClassExpression" && node.type !== "TSTypeAliasDeclaration" &&
    node.type !== "TSInterfaceDeclaration") return false;
  return node.typeParameters?.params.some((param) => param.name.name === name) === true;
}

function findTypeAliasInStatements(statements: readonly ESTree.Statement[], name: string): ESTree.TSTypeAliasDeclaration | null {
  for (const statement of statements) {
    if (statement.type === "TSTypeAliasDeclaration" && statement.id.name === name) return statement;
    if (statement.type === "ExportNamedDeclaration" && statement.declaration?.type === "TSTypeAliasDeclaration" &&
      statement.declaration.id.name === name) return statement.declaration;
  }
  return null;
}

function isDynamicKeyNarrowed(source: SourceCode, property: Node, callSite: Node): boolean {
  const key = unwrapExpression(property);
  return key.type === "Identifier" && isIdentifierNarrowed(source, key, callSite);
}

function isIdentifierNarrowed(source: SourceCode, identifier: Identifier, callSite: Node): boolean {
  const variable = findVariable(source.getScope(identifier), identifier.name);
  return variable !== null && isNarrowedBefore(callSite, variable);
}

function narrowingTestRanges(node: Node, scopeBlock: Node): [number, number][] {
  const ranges: [number, number][] = [];
  let current: Node = node;
  for (let parent = parentOf(current); parent !== null; current = parent, parent = parentOf(current)) {
    if ((parent.type === "IfStatement" || parent.type === "ConditionalExpression") && parent.test !== current) ranges.push(parent.test.range);
    else if (parent.type === "SwitchStatement" && parent.discriminant !== current) ranges.push(parent.discriminant.range);
    else if (parent.type === "LogicalExpression" && parent.right === current) ranges.push(parent.left.range);
    else if (parent.type === "BlockStatement" || parent.type === "Program") collectEarlyGuardRanges(parent.body, current, ranges);
    else if (parent.type === "SwitchCase") collectEarlyGuardRanges(parent.consequent, current, ranges);
    if (parent === scopeBlock) break;
  }
  return ranges;
}

function collectEarlyGuardRanges(statements: readonly ESTree.Statement[], target: Node, ranges: [number, number][]): void {
  for (const statement of statements) {
    if (statement === target) break;
    if (statement.type === "IfStatement" && (terminates(statement.consequent) || (statement.alternate !== null && terminates(statement.alternate)))) {
      ranges.push(statement.test.range);
    }
  }
}

function terminates(statement: ESTree.Statement): boolean {
  if (statement.type === "ReturnStatement" || statement.type === "ThrowStatement" ||
    statement.type === "ContinueStatement" || statement.type === "BreakStatement") return true;
  if (statement.type === "IfStatement") return statement.alternate !== null && terminates(statement.consequent) && terminates(statement.alternate);
  if (statement.type !== "BlockStatement") return false;
  const last = statement.body.at(-1);
  return last !== undefined && terminates(last);
}

function isReadonlyObjectCall(source: SourceCode, call: ESTree.CallExpression): boolean {
  const callee = unwrapExpression(call.callee);
  if (callee.type !== "MemberExpression" || !isGlobalName(source, unwrapExpression(callee.object), OBJECT)) return false;
  const method = getPropertyName(callee);
  return method !== null && READONLY_OBJECT_METHODS.has(method);
}

function staticObjectKey(node: Node): string | null {
  const text = staticString(node);
  if (text !== null) return text;
  return node.type === "Literal" && typeof node.value === "number" ? String(node.value) : null;
}

function staticArrayIndex(node: Node): number | null {
  if (node.type !== "Literal") return null;
  if (typeof node.value === "number" && Number.isInteger(node.value) && node.value >= 0) return node.value;
  return typeof node.value === "string" && NON_NEGATIVE_INT_STRING.test(node.value) ? Number(node.value) : null;
}

function frozenArgument(source: SourceCode, node: Node): Node | null {
  if (node.type !== "CallExpression" || node.arguments.length !== 1) return null;
  const callee = unwrapExpression(node.callee);
  if (callee.type !== "MemberExpression" || !isGlobalName(source, unwrapExpression(callee.object), OBJECT) ||
    getPropertyName(callee) !== "freeze") return null;
  const [frozen] = node.arguments;
  return frozen !== undefined && frozen.type !== "SpreadElement" ? unwrapExpression(frozen) : null;
}
