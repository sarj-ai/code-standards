/**
 * @fileoverview no-shared-mutable-zod-fallback — Pass a factory function to Zod catch and nested or uncloned default fallbacks so parses do not share mutable state.
 */

import { defineRule, tsReference, type ESTree, type Identifier, type Node, type SourceCode, type TsVariable } from "../types.js";
import { forEachOwnAstChild, outerExpression, parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { importSpecifierName } from "../utils/import-specifier-name.js";
import { isGeneratedFile } from "../utils/paths.js";
import {
  stableValueBinding,
  typeOnlyReference,
  writtenMember,
} from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName, staticPropertyName } from "../utils/static-string.js";
import { isZodModule } from "../utils/zod.js";
import { NON_SCHEMA_METHODS } from "./_zod-schema.js";

const NAME = "no-shared-mutable-zod-fallback";
const SUMMARY =
  "Pass a factory function to Zod catch and nested or uncloned default fallbacks so parses do not share mutable state.";
const ZOD_REEXPORT = "@hono/zod-openapi";
const ZOD_V3_RE = /^zod\/v3(?:$|[-/])/u;
const NAMESPACED_FACTORIES: ReadonlySet<string> = new Set(["coerce", "iso"]);
const SCHEMA_FACTORIES: ReadonlySet<string> = new Set([
  "any", "array", "base64", "base64url", "bigint", "boolean", "catch", "cidrv4", "cidrv6", "codec", "cuid",
  "cuid2", "custom", "date", "default", "_default", "discriminatedUnion", "e164", "email", "emoji", "enum",
  "file", "float32", "float64", "guid", "hash", "hex", "hostname", "httpUrl", "instanceof", "int", "int32",
  "int64", "intersection", "ipv4", "ipv6", "json", "jwt", "ksuid", "lazy", "literal", "looseObject",
  "looseRecord", "mac", "map", "nan", "nanoid", "nativeEnum", "never", "nonoptional", "null", "nullable",
  "nullish", "number", "object", "optional", "partialRecord", "pipe", "prefault", "preprocess", "promise",
  "readonly", "record", "set", "strictObject", "string", "stringFormat", "stringbool", "symbol",
  "templateLiteral", "tuple", "uint32", "uint64", "ulid", "undefined", "union", "unknown", "url", "uuid",
  "uuidv4", "uuidv6", "uuidv7", "void", "xid", "xor",
  "coerce.bigint", "coerce.boolean", "coerce.date", "coerce.number", "coerce.string",
  "iso.date", "iso.datetime", "iso.duration", "iso.time",
]);
const ALL_NON_SCHEMA_METHODS: ReadonlySet<string> = new Set([
  ...NON_SCHEMA_METHODS,
  "apply", "safeValidate", "safeValidateAsync", "validate", "validateAsync",
]);
const PRESERVING_SUFFIXES: ReadonlySet<string> = new Set([
  "and", "array", "brand", "catch", "check", "clone", "default", "describe", "exactOptional", "meta",
  "nonoptional", "nullable", "nullish", "openapi", "optional", "or", "prefault", "refine", "register",
  "superRefine",
]);
const IMMEDIATE_PARSE_METHODS: ReadonlySet<string> = new Set([
  "decode", "decodeAsync", "parse", "parseAsync", "safeDecode", "safeDecodeAsync",
  "safeParse", "safeParseAsync", "spa",
]);
const STANDALONE_PRESERVING_WRAPPERS: ReadonlySet<string> = new Set([
  "nonoptional", "nullable", "nullish", "optional",
]);
const STANDALONE_PARSE_WRAPPERS: ReadonlySet<string> = new Set([
  "decode", "decodeAsync", "parse", "parseAsync", "safeDecode", "safeDecodeAsync",
  "safeParse", "safeParseAsync",
]);
const STANDALONE_TRANSFORM_WRAPPERS: ReadonlySet<string> = new Set([
  "encode", "encodeAsync", "pipe", "safeEncode", "safeEncodeAsync",
]);
const OBJECT_SHAPE_FACTORIES: ReadonlySet<string> = new Set(["looseObject", "object", "strictObject"]);
const EXTENSION_METHODS: ReadonlySet<string> = new Set(["extend", "safeExtend"]);
const SCHEMA_ARG_METHODS: ReadonlySet<string> = new Set(["and", "catchall", "merge", "or"]);
const SCHEMA_FIRST_ARG_FACTORIES: ReadonlySet<string> = new Set([
  "array", "catch", "default", "_default", "nonoptional", "nullable", "nullish", "optional",
  "prefault", "promise", "readonly", "set",
]);
const SCHEMA_SECOND_ARG_FACTORIES: ReadonlySet<string> = new Set(["preprocess", "tuple"]);
const SCHEMA_PAIR_ARG_FACTORIES: ReadonlySet<string> = new Set([
  "codec", "intersection", "looseRecord", "map", "partialRecord", "pipe", "record",
]);
const SCHEMA_LIST_FACTORIES: ReadonlySet<string> = new Set(["discriminatedUnion", "tuple", "union", "xor"]);
const INTERNAL_SLOT_CONSTRUCTORS: ReadonlySet<string> = new Set([
  "AggregateError", "ArrayBuffer", "BigInt64Array", "BigUint64Array", "DataView", "Date", "Float16Array",
  "Float32Array", "Float64Array", "FormData", "Headers", "Int8Array", "Int16Array", "Int32Array",
  "SharedArrayBuffer", "Uint8Array", "Uint8ClampedArray", "Uint16Array", "Uint32Array", "URL",
  "URLSearchParams",
]);
const ERROR_CONSTRUCTORS: ReadonlySet<string> = new Set([
  "Error", "EvalError", "RangeError", "ReferenceError", "SyntaxError", "TypeError", "URIError",
]);
const TYPED_ARRAY_CONSTRUCTORS: ReadonlySet<string> = new Set([
  "BigInt64Array", "BigUint64Array", "Float16Array", "Float32Array", "Float64Array",
  "Int8Array", "Int16Array", "Int32Array", "Uint8Array", "Uint8ClampedArray", "Uint16Array", "Uint32Array",
]);
const BUFFER_FACTORY_METHODS: ReadonlySet<string> = new Set(["alloc", "allocUnsafe", "allocUnsafeSlow", "from"]);
const GLOBAL_OBJECT_NAMES: ReadonlySet<string> = new Set(["global", "globalThis", "self", "window"]);
const MUTATOR_OBJECT_METHODS: ReadonlySet<string> = new Set(["assign", "defineProperties", "defineProperty"]);
const MUTATOR_REFLECT_METHODS: ReadonlySet<string> = new Set(["defineProperty", "set"]);
const REUSABLE_SCOPE_TYPES: ReadonlySet<string> = new Set([
  "ArrowFunctionExpression", "DoWhileStatement", "ForInStatement", "ForOfStatement",
  "ForStatement", "FunctionDeclaration", "FunctionExpression", "WhileStatement",
]);
const EARLY_EXIT_TYPES: ReadonlySet<string> = new Set([
  "BreakStatement", "ContinueStatement", "ReturnStatement", "ThrowStatement",
]);

type Protection = "none" | "shallow-frozen" | "shallow-cloned";
type BindingStatus = "abstain" | "shallow-frozen" | "unfrozen";
type FactoryNode = ESTree.ArrowFunctionExpression | ESTree.Function;
type OuterChainEffect = "abstain" | "immediate-parse" | "preserve" | "readonly";
type DefaultLeak = "nested" | "uncloned";
type StaticPrimitive = bigint | boolean | null | number | string | undefined;
type MessageId =
  | "sharedMutableCatch"
  | "sharedMutableCatchFactory"
  | "sharedMutableDefaultNested"
  | "sharedMutableDefaultUncloned";

interface BindingSummary {
  readonly abstain: boolean;
  readonly mutated: boolean;
  readonly declStmt: Node | null;
  readonly freezeStmts: readonly Node[];
}

type ReferenceOutcome =
  | { readonly kind: "abstain" }
  | { readonly kind: "mutated" }
  | { readonly kind: "none" }
  | { readonly kind: "frozen"; readonly freezeStmts: readonly Node[] };

interface OuterChainResult {
  readonly effect: OuterChainEffect;
  readonly readonly: boolean;
  readonly top: Node;
}

type OuterStep =
  | { readonly action: "stop" }
  | { readonly action: "abstain" }
  | { readonly action: "immediate-parse" }
  | { readonly action: "continue"; readonly next: Node; readonly readonly: boolean };

interface TargetCall {
  readonly kind: "catch" | "default";
  readonly argument: ESTree.Expression;
}

interface LocalInitializer {
  readonly variable: TsVariable;
  readonly declaration: ESTree.VariableDeclarator;
  readonly value: ESTree.Expression;
}

interface ResolvedProperty {
  readonly value: Node;
  readonly fromOuterSpread: boolean;
}

interface ResolvedObjectProperties {
  readonly named: Map<string, ResolvedProperty>;
  readonly computed: ResolvedProperty[];
}

const BINDING_SUMMARY_CACHE = new WeakMap<ESTree.Program, WeakMap<TsVariable, BindingSummary | "visiting">>();
const SCHEMA_SAFE_CACHE = new WeakMap<ESTree.Program, WeakMap<TsVariable, boolean>>();
const GLOBAL_MUTATED_CACHE = new WeakMap<ESTree.Program, Map<string, boolean>>();
const LOCAL_INIT_CACHE = new WeakMap<ESTree.Program, WeakMap<TsVariable, LocalInitializer | null>>();
const DYNAMIC_CODE_CACHE = new WeakMap<ESTree.Program, boolean>();

function hasDynamicCodeExecution(source: Readonly<SourceCode>): boolean {
  const cached = DYNAMIC_CODE_CACHE.get(source.ast);
  if (cached !== undefined) return cached;
  const found = source.scopeManager.scopes.some((scope) =>
    scope.references.some((rawReference) => {
      const reference = tsReference(rawReference);
      if (typeOnlyReference(reference)) return false;
      return isDynamicCodeReference(reference.identifier, source);
    }),
  );
  DYNAMIC_CODE_CACHE.set(source.ast, found);
  return found;
}

function isDynamicCodeReference(id: Identifier, source: Readonly<SourceCode>): boolean {
  if (findVariable(source.getScope(id), id.name)?.defs.length) return false;
  if (id.name === "eval" || id.name === "Function") {
    return isInvokedAsCallee(outerExpression(id));
  }
  if (!GLOBAL_OBJECT_NAMES.has(id.name)) return false;
  const value = outerExpression(id);
  const member = parentOf(value);
  if (member?.type !== "MemberExpression" || member.object !== value) return false;
  const key = staticPropertyName(member, source);
  return (key === "eval" || key === "Function") && isInvokedAsCallee(outerExpression(member));
}

function isInvokedAsCallee(node: Node): boolean {
  const parent = parentOf(node);
  return (parent?.type === "CallExpression" || parent?.type === "NewExpression") && parent.callee === node;
}

function namespaceStable(source: Readonly<SourceCode>): boolean {
  return source.scopeManager.scopes.every((scope) =>
    scope.references.every((rawReference) => {
      const reference = tsReference(rawReference);
      if (typeOnlyReference(reference)) return true;
      const node = reference.identifier;
      const imported = zod4ImportName(node, source, 0);
      if (imported === null) return true;
      const value = outerExpression(node);
      if (isMutatedTargetArgument(value, source)) return false;
      const parent = parentOf(value);
      if (parent?.type !== "MemberExpression" || parent.object !== value) return true;
      if (writtenMember(parent)) return false;
      const nested = parentOf(outerExpression(parent));
      return !(nested?.type === "MemberExpression" && nested.object === outerExpression(parent) && writtenMember(nested));
    }),
  );
}

function diagnoseFallbackCall(node: ESTree.CallExpression, source: Readonly<SourceCode>): {
  readonly node: ESTree.Expression;
  readonly messageId: MessageId;
} | null {
  const outer = inspectOuterChain(node, source);
  if (outer.effect === "abstain") return null;
  const target = targetFallbackCall(node, outer.top, source);
  if (target === null) return null;
  const unwrapped = unwrapExpression(target.argument);
  if (outer.effect === "immediate-parse") {
    return diagnoseImmediateParseCall(node, target, unwrapped, outer.readonly, source);
  }
  if (target.kind === "default") {
    return diagnoseDefaultArgument(target.argument, unwrapped, outer.readonly, source);
  }
  return diagnoseCatchArgument(target.argument, unwrapped, outer.readonly ? "shallow-frozen" : "none", source);
}

function diagnoseImmediateParseCall(
  call: ESTree.CallExpression,
  target: TargetCall,
  unwrapped: Node,
  isReadonly: boolean,
  source: Readonly<SourceCode>,
): { readonly node: ESTree.Expression; readonly messageId: MessageId } | null {
  const scope = enclosingReusableScope(call);
  if (scope === null) return null;
  if (target.kind === "default") {
    if (unwrapped.type === "ArrowFunctionExpression" || unwrapped.type === "FunctionExpression") return null;
    const leak = classifyCapturedDefaultLeak(unwrapped, [scope], source, isReadonly, 0);
    if (leak === null) return null;
    return {
      node: target.argument,
      messageId: leak === "uncloned" ? "sharedMutableDefaultUncloned" : "sharedMutableDefaultNested",
    };
  }
  const protection: Protection = isReadonly ? "shallow-frozen" : "none";
  const fn = resolveCatchFactory(unwrapped, source);
  if (fn !== null) {
    const boundaries: readonly Node[] = [scope, fn];
    const returns = returnedExpressions(fn);
    if (!returns.some((expr) => hasCapturedMutable(expr, boundaries, source, protection, 0))) return null;
    return { node: target.argument, messageId: "sharedMutableCatchFactory" };
  }
  if (!hasCapturedMutable(unwrapped, [scope], source, protection, 0)) return null;
  return { node: target.argument, messageId: "sharedMutableCatch" };
}

function diagnoseDefaultArgument(
  reportNode: ESTree.Expression,
  unwrapped: Node,
  isReadonly: boolean,
  source: Readonly<SourceCode>,
): { readonly node: ESTree.Expression; readonly messageId: MessageId } | null {
  if (unwrapped.type === "ArrowFunctionExpression" || unwrapped.type === "FunctionExpression") return null;
  const leak = classifyDefaultLeak(unwrapped, source, isReadonly, 0);
  if (leak === null) return null;
  return {
    node: reportNode,
    messageId: leak === "uncloned" ? "sharedMutableDefaultUncloned" : "sharedMutableDefaultNested",
  };
}

function diagnoseCatchArgument(
  reportNode: ESTree.Expression,
  unwrapped: Node,
  protection: Protection,
  source: Readonly<SourceCode>,
): { readonly node: ESTree.Expression; readonly messageId: MessageId } | null {
  const fn = resolveCatchFactory(unwrapped, source);
  if (fn !== null) {
    const returns = returnedExpressions(fn);
    if (!returns.some((expr) => hasCapturedMutable(expr, [fn], source, protection, 0))) return null;
    return { node: reportNode, messageId: "sharedMutableCatchFactory" };
  }
  if (!hasMutableValue(unwrapped, source, protection, 0)) return null;
  return { node: reportNode, messageId: "sharedMutableCatch" };
}

function enclosingReusableScope(node: Node): Node | null {
  for (let current = parentOf(node); current !== null; current = parentOf(current)) {
    if (REUSABLE_SCOPE_TYPES.has(current.type)) return current;
  }
  return null;
}

function targetFallbackCall(
  node: ESTree.CallExpression,
  outerTop: Node,
  source: Readonly<SourceCode>,
): TargetCall | null {
  if (node.optional) return null;
  const factory = zod4Factory(node.callee, source);
  if (factory === "catch" || factory === "default" || factory === "_default") {
    if (node.arguments.length !== 2) return null;
    const [schemaArg, fallbackArg] = node.arguments;
    if (schemaArg === undefined || schemaArg.type === "SpreadElement" ||
      fallbackArg === undefined || fallbackArg.type === "SpreadElement") {
      return null;
    }
    return { kind: factory === "catch" ? "catch" : "default", argument: fallbackArg };
  }
  const callee = unwrapExpression(node.callee);
  if (callee.type !== "MemberExpression" || callee.optional || node.arguments.length !== 1) return null;
  const method = getPropertyName(callee);
  if (method !== "catch" && method !== "default") return null;
  const [fallbackArg] = node.arguments;
  if (fallbackArg === undefined || fallbackArg.type === "SpreadElement") return null;
  const allowWeakPipe = method === "catch" && resolveCatchFactory(unwrapExpression(fallbackArg), source) === null;
  return isZodSchema(callee.object, source, 0, allowWeakPipe) || isInZodSchemaPosition(outerTop, source)
    ? { kind: method, argument: fallbackArg }
    : null;
}

function inspectOuterChain(node: ESTree.CallExpression, source: Readonly<SourceCode>): OuterChainResult {
  let current: Node = outerExpression(node);
  let sawReadonly = false;
  for (;;) {
    const step = outerChainStep(current, source);
    if (step.action === "abstain") return { effect: "abstain", readonly: sawReadonly, top: current };
    if (step.action === "immediate-parse") return { effect: "immediate-parse", readonly: sawReadonly, top: current };
    if (step.action === "stop") break;
    sawReadonly ||= step.readonly;
    current = step.next;
  }
  return { effect: sawReadonly ? "readonly" : "preserve", readonly: sawReadonly, top: current };
}

function outerChainStep(current: Node, source: Readonly<SourceCode>): OuterStep {
  const parent = parentOf(current);
  if (parent?.type === "MemberExpression" && parent.object === current) {
    return outerMemberStep(parent, source);
  }
  if (parent?.type === "CallExpression" && !parent.optional && parent.arguments[0] === current) {
    return outerWrapperStep(parent, source);
  }
  return { action: "stop" };
}

function outerMemberStep(member: ESTree.MemberExpression, source: Readonly<SourceCode>): OuterStep {
  const method = getPropertyName(member);
  const callee = outerExpression(member);
  const call = parentOf(callee);
  if (member.optional || call?.type !== "CallExpression" || call.optional || call.callee !== callee || method === null) {
    return { action: "abstain" };
  }
  if (method === "readonly") {
    return isGlobalUnmutated(source, "Object")
      ? { action: "continue", next: outerExpression(call), readonly: true }
      : { action: "abstain" };
  }
  if (method === "meta" && call.arguments.length === 0) return { action: "abstain" };
  if (PRESERVING_SUFFIXES.has(method) ||
    ((method === "transform" || method === "overwrite") && isIdentityTransformCall(call, source))) {
    return { action: "continue", next: outerExpression(call), readonly: false };
  }
  return IMMEDIATE_PARSE_METHODS.has(method) ? { action: "immediate-parse" } : { action: "abstain" };
}

function outerWrapperStep(call: ESTree.CallExpression, source: Readonly<SourceCode>): OuterStep {
  const wrapper = zod4Factory(call.callee, source);
  if (wrapper === null) return { action: "stop" };
  if (wrapper === "readonly") {
    return isGlobalUnmutated(source, "Object")
      ? { action: "continue", next: outerExpression(call), readonly: true }
      : { action: "abstain" };
  }
  if (STANDALONE_PRESERVING_WRAPPERS.has(wrapper)) {
    return { action: "continue", next: outerExpression(call), readonly: false };
  }
  if (STANDALONE_PARSE_WRAPPERS.has(wrapper)) return { action: "immediate-parse" };
  return STANDALONE_TRANSFORM_WRAPPERS.has(wrapper) ? { action: "abstain" } : { action: "stop" };
}

function isIdentityTransformCall(call: ESTree.CallExpression, source: Readonly<SourceCode>): boolean {
  if (call.arguments.length !== 1) return false;
  const [arg] = call.arguments;
  if (arg === undefined || arg.type === "SpreadElement") return false;
  const fn = unwrapExpression(arg);
  if ((fn.type !== "ArrowFunctionExpression" && fn.type !== "FunctionExpression") ||
    fn.async || ("generator" in fn && fn.generator) || fn.params.length < 1 || fn.body === null) {
    return false;
  }
  const [param] = fn.params;
  if (param?.type !== "Identifier") return false;
  const returnedExpr = singleStatementReturn(fn.body);
  if (returnedExpr === null) return false;
  const returned = unwrapExpression(returnedExpr);
  if (returned.type !== "Identifier" || returned.name !== param.name) return false;
  const variable = findVariable(source.getScope(returned), returned.name);
  return variable?.defs.length === 1 && variable.defs[0]?.name === param;
}

function singleStatementReturn(body: ESTree.Expression | ESTree.FunctionBody): ESTree.Expression | null {
  if (body.type !== "BlockStatement") return body;
  const [only, extra] = body.body;
  return only?.type === "ReturnStatement" && extra === undefined ? only.argument : null;
}

function classifyCapturedDefaultLeak(
  input: Node,
  boundaries: readonly Node[],
  source: Readonly<SourceCode>,
  isFrozen: boolean,
  depth: number,
): DefaultLeak | null {
  if (depth >= 12) return null;
  const node = unwrapExpression(input);
  if (node.type === "Identifier") {
    const initializer = stableLocalInitializer(source, node);
    if (initializer === null) return null;
    if (isInsideAnyRange(initializer.declaration, boundaries)) {
      return classifyCapturedDefaultLeak(initializer.value, boundaries, source, isFrozen, depth + 1);
    }
    const status = bindingStatusAt(initializer.variable, node, source);
    if (status === "abstain") return null;
    return classifyDefaultLeak(initializer.value, source, isFrozen || status === "shallow-frozen", depth + 1);
  }
  const frozenArg = objectFreezeTarget(node, source);
  if (frozenArg !== null) {
    return isGlobalUnmutated(source, "Object")
      ? classifyCapturedDefaultLeak(frozenArg, boundaries, source, true, depth + 1)
      : null;
  }
  const branches = branchExpressions(node, source);
  if (branches !== null) {
    for (const branch of branches) {
      const leak = classifyCapturedDefaultLeak(branch, boundaries, source, isFrozen, depth + 1);
      if (leak !== null) return leak;
    }
    return null;
  }
  return containerHasCapturedMutable(node, boundaries, source, isFrozen ? "shallow-frozen" : "shallow-cloned", depth + 1)
    ? "nested"
    : null;
}

function classifyDefaultLeak(
  input: Node,
  source: Readonly<SourceCode>,
  isFrozen: boolean,
  depth: number,
): DefaultLeak | null {
  if (depth >= 12) return null;
  const node = unwrapExpression(input);
  if (node.type === "Identifier") {
    const initializer = stableLocalInitializer(source, node);
    if (initializer === null) return null;
    const status = bindingStatusAt(initializer.variable, node, source);
    return status === "abstain"
      ? null
      : classifyDefaultLeak(initializer.value, source, isFrozen || status === "shallow-frozen", depth + 1);
  }
  const unwrapped = unwrapDefaultCallWrapper(node, source, isFrozen);
  if (unwrapped !== undefined) {
    return unwrapped === null
      ? null
      : classifyDefaultLeak(unwrapped.node, source, unwrapped.isFrozen, depth + 1);
  }
  if (isUnclonedMutableAt(node, source, isFrozen, depth)) return "uncloned";
  const branches = branchExpressions(node, source);
  if (branches !== null) {
    for (const branch of branches) {
      const leak = classifyDefaultLeak(branch, source, isFrozen, depth + 1);
      if (leak !== null) return leak;
    }
    return null;
  }
  return containerHasNestedMutable(node, source, isFrozen, depth + 1) ? "nested" : null;
}

function unwrapDefaultCallWrapper(
  node: Node,
  source: Readonly<SourceCode>,
  isFrozen: boolean,
): { readonly node: Node; readonly isFrozen: boolean } | null | undefined {
  const frozenArg = objectFreezeTarget(node, source);
  if (frozenArg !== null) {
    return isGlobalUnmutated(source, "Object") ? { node: frozenArg, isFrozen: true } : null;
  }
  const clonedArg = structuredCloneTarget(node, source);
  if (clonedArg !== null) return { node: unwrapObjectFreeze(clonedArg, source), isFrozen };
  const assignSingle = singleArgObjectAssignTarget(node, source);
  if (assignSingle !== null) return { node: assignSingle, isFrozen };
  return undefined;
}

function containerHasNestedMutable(
  node: Node,
  source: Readonly<SourceCode>,
  isFrozen: boolean,
  depth: number,
): boolean {
  if (node.type === "ArrayExpression") return arrayHasMutableElement(node, source, depth);
  if (node.type === "ObjectExpression") return objectHasMutableProperty(node, source, depth);
  const mapNew = builtInNewCall(node, "Map", source);
  if (mapNew !== null) return mapHasMutableEntry(mapNew, source, depth);
  const setNew = builtInNewCall(node, "Set", source);
  if (setNew !== null) return setHasMutableElement(setNew, source, depth);
  return factoryCallHasNestedMutable(node, source, isFrozen, depth);
}

function factoryCallHasNestedMutable(
  node: Node,
  source: Readonly<SourceCode>,
  isFrozen: boolean,
  depth: number,
): boolean {
  const newArray = builtInNewCall(node, "Array", source);
  if (newArray !== null) return argsHaveMutableValue(newArray.arguments, source, depth);
  const newObject = builtInNewCall(node, "Object", source);
  if (newObject !== null) {
    const [arg] = newObject.arguments;
    return arg !== undefined && arg.type !== "SpreadElement" && classifyDefaultLeak(arg, source, isFrozen, depth) !== null;
  }
  if (node.type !== "CallExpression" || node.optional) return false;
  const callee = unwrapExpression(node.callee);
  if (callee.type !== "MemberExpression" || callee.optional) return false;
  const receiver = unwrapExpression(callee.object);
  const method = getPropertyName(callee);
  if (receiver.type !== "Identifier" || method === null) return false;
  if (receiver.name === "Array" && !isLocalShadowed(receiver, source) && isGlobalUnmutated(source, "Array")) {
    return arrayFactoryHasNestedMutable(method, node.arguments, source, depth);
  }
  if (receiver.name === "Object" && !isLocalShadowed(receiver, source) && isGlobalUnmutated(source, "Object")) {
    return objectFactoryHasNestedMutable(method, node.arguments, source, depth);
  }
  return false;
}

function arrayFactoryHasNestedMutable(
  method: string,
  args: readonly (ESTree.Expression | ESTree.SpreadElement)[],
  source: Readonly<SourceCode>,
  depth: number,
): boolean {
  if (method === "of") return argsHaveMutableValue(args, source, depth);
  if (method === "from" && args.length === 1) {
    const [iterable] = args;
    if (iterable === undefined || iterable.type === "SpreadElement") return false;
    const arr = resolveIterableArray(iterable, source, depth);
    return arr !== null && arrayHasMutableElement(arr, source, depth);
  }
  return false;
}

function objectFactoryHasNestedMutable(
  method: string,
  args: readonly (ESTree.Expression | ESTree.SpreadElement)[],
  source: Readonly<SourceCode>,
  depth: number,
): boolean {
  if (method === "fromEntries" && args.length === 1) {
    const [entriesArg] = args;
    if (entriesArg === undefined || entriesArg.type === "SpreadElement") return false;
    const entries = resolveEntriesArray(entriesArg, source, depth);
    return entries !== null && fromEntriesHasMutableValue(entries, source, depth);
  }
  if (method === "assign" && args.length >= 2) {
    const merged = mergeAssignProperties(args, source, depth, null);
    return [...merged.named.values(), ...merged.computed].some(
      (entry) => hasMutableValue(entry.value, source, "none", depth + 1),
    );
  }
  return false;
}

function mergeAssignProperties(
  args: readonly (ESTree.Expression | ESTree.SpreadElement)[],
  source: Readonly<SourceCode>,
  depth: number,
  boundaries: readonly Node[] | null,
): ResolvedObjectProperties {
  const named = new Map<string, ResolvedProperty>();
  const computed: ResolvedProperty[] = [];
  for (const arg of args) {
    if (arg.type === "SpreadElement") {
      named.clear();
      continue;
    }
    const isOuter = isOuterSpreadSource(arg, boundaries, source, depth + 1);
    const arr = resolveArrayLiteral(arg, source, depth);
    if (arr !== null) {
      mergeArrayIntoProperties(arr, named, source, depth, boundaries, isOuter);
      continue;
    }
    const obj = resolveObjectLiteral(arg, source, depth);
    if (obj === null) {
      named.clear();
      continue;
    }
    const resolved = resolveObjectProperties(obj, source, depth, boundaries, isOuter);
    for (const [key, entry] of resolved.named) named.set(key, entry);
    computed.push(...resolved.computed);
  }
  return { named, computed };
}

function mergeArrayIntoProperties(
  arr: ESTree.ArrayExpression,
  named: Map<string, ResolvedProperty>,
  source: Readonly<SourceCode>,
  depth: number,
  boundaries: readonly Node[] | null,
  fromOuterSpread: boolean,
): void {
  let index = 0;
  for (const element of arr.elements) {
    if (element === null) {
      index += 1;
      continue;
    }
    if (element.type === "SpreadElement") {
      const spreadArr = resolveArrayLiteral(element.argument, source, depth + 1);
      if (spreadArr === null) {
        named.clear();
        return;
      }
      const nextOuter = fromOuterSpread || isOuterSpreadSource(element.argument, boundaries, source, depth + 1);
      index = appendResolvedElements(spreadArr, named, index, nextOuter);
      continue;
    }
    named.set(String(index), { value: element, fromOuterSpread });
    index += 1;
  }
}

function appendResolvedElements(
  arr: ESTree.ArrayExpression,
  named: Map<string, ResolvedProperty>,
  startIndex: number,
  fromOuterSpread: boolean,
): number {
  let index = startIndex;
  for (const element of arr.elements) {
    if (element !== null && element.type !== "SpreadElement") {
      named.set(String(index), { value: element, fromOuterSpread });
    }
    index += 1;
  }
  return index;
}

function fromEntriesHasMutableValue(
  entries: ESTree.ArrayExpression,
  source: Readonly<SourceCode>,
  depth: number,
): boolean {
  if (depth >= 12) return false;
  const named = new Map<string, Node>();
  const dynamic: Node[] = [];
  for (const element of entries.elements) {
    if (element === null) continue;
    if (element.type === "SpreadElement") {
      const nested = resolveArrayLiteral(element.argument, source, depth + 1);
      if (nested !== null && fromEntriesHasMutableValue(nested, source, depth + 1)) return true;
      continue;
    }
    recordEntryValue(element, named, dynamic, source, depth + 1);
  }
  return [...named.values(), ...dynamic].some((value) => hasMutableValue(value, source, "none", depth + 1));
}

function recordEntryValue(
  element: ESTree.Expression,
  named: Map<string, Node>,
  dynamic: Node[],
  source: Readonly<SourceCode>,
  depth: number,
): void {
  const pair = resolveArrayLiteral(element, source, depth);
  if (pair === null) return;
  const [key, value] = pair.elements;
  if (value == null || value.type === "SpreadElement") return;
  const staticKey = key != null && key.type !== "SpreadElement" ? staticScalarKey(key) : null;
  if (staticKey !== null) named.set(staticKey, value);
  else dynamic.push(value);
}

function staticScalarKey(input: Node): string | null {
  const node = unwrapExpression(input);
  if (node.type === "Literal" && !("regex" in node) &&
    (typeof node.value === "string" || typeof node.value === "number")) {
    return String(node.value);
  }
  return null;
}

function resolveCatchFactory(node: Node, source: Readonly<SourceCode>): FactoryNode | null {
  const inline = isCatchCallbackNode(node);
  if (inline !== null) return inline;
  if (node.type !== "Identifier") return null;
  const fn = resolveLocalFunction(node, source);
  return fn !== null ? isCatchCallbackNode(fn) : null;
}

function isCatchCallbackNode(node: Node): FactoryNode | null {
  if (node.type !== "ArrowFunctionExpression" && node.type !== "FunctionExpression" && node.type !== "FunctionDeclaration") {
    return null;
  }
  return !node.async && !("generator" in node && node.generator) && node.params.length <= 1 ? node : null;
}

function returnedExpressions(fn: FactoryNode): readonly ESTree.Expression[] {
  if (fn.body === null) return [];
  if (fn.body.type !== "BlockStatement") return [fn.body];
  const returns: ESTree.Expression[] = [];
  const collect = (node: Node): void => {
    if (node.type === "ArrowFunctionExpression" || node.type === "FunctionExpression" ||
      node.type === "FunctionDeclaration" || node.type === "ClassDeclaration" || node.type === "ClassExpression") {
      return;
    }
    if (node.type === "ReturnStatement") {
      if (node.argument !== null) returns.push(node.argument);
      return;
    }
    forEachOwnAstChild(node, collect);
  };
  for (const statement of fn.body.body) collect(statement);
  return returns;
}

function hasCapturedMutable(
  input: Node,
  boundaries: readonly Node[],
  source: Readonly<SourceCode>,
  protection: Protection,
  depth: number,
): boolean {
  if (depth >= 12) return false;
  const node = unwrapExpression(input);
  if (node.type === "Identifier") {
    return identifierHasCapturedMutable(node, boundaries, source, protection, depth);
  }
  const frozenArg = objectFreezeTarget(node, source);
  if (frozenArg !== null) {
    if (!isGlobalUnmutated(source, "Object")) return false;
    return hasCapturedMutable(frozenArg, boundaries, source, shallowFreezeProtection(protection), depth + 1);
  }
  const branches = branchExpressions(node, source);
  if (branches !== null) {
    return branches.some((branch) => hasCapturedMutable(branch, boundaries, source, protection, depth + 1));
  }
  return containerHasCapturedMutable(node, boundaries, source, protection, depth + 1);
}

function containerHasCapturedMutable(
  node: Node,
  boundaries: readonly Node[],
  source: Readonly<SourceCode>,
  protection: Protection,
  depth: number,
): boolean {
  if (node.type === "ArrayExpression") return arrayHasCapturedMutable(node, boundaries, source, depth);
  if (node.type === "ObjectExpression") return objectHasCapturedProperty(node, boundaries, source, depth);
  const mapNew = builtInNewCall(node, "Map", source);
  if (mapNew !== null) return mapHasCapturedEntry(mapNew, boundaries, source, depth);
  const setNew = builtInNewCall(node, "Set", source);
  if (setNew !== null) return setHasCapturedElement(setNew, boundaries, source, depth);
  return factoryCallHasCapturedMutable(node, boundaries, source, protection, depth);
}

function factoryCallHasCapturedMutable(
  node: Node,
  boundaries: readonly Node[],
  source: Readonly<SourceCode>,
  protection: Protection,
  depth: number,
): boolean {
  const newArray = builtInNewCall(node, "Array", source);
  if (newArray !== null) return argsHaveCapturedMutable(newArray.arguments, boundaries, source, depth);
  const newObject = builtInNewCall(node, "Object", source);
  if (newObject !== null) {
    const [arg] = newObject.arguments;
    return arg !== undefined && arg.type !== "SpreadElement" &&
      hasCapturedMutable(arg, boundaries, source, protection, depth);
  }
  if (node.type !== "CallExpression" || node.optional) return false;
  const callee = unwrapExpression(node.callee);
  if (callee.type !== "MemberExpression" || callee.optional) return false;
  const receiver = unwrapExpression(callee.object);
  const method = getPropertyName(callee);
  if (receiver.type !== "Identifier" || method === null) return false;
  if (receiver.name === "Array" && !isLocalShadowed(receiver, source) && isGlobalUnmutated(source, "Array")) {
    return arrayFactoryHasCapturedMutable(method, node.arguments, boundaries, source, depth);
  }
  if (receiver.name === "Object" && !isLocalShadowed(receiver, source) && isGlobalUnmutated(source, "Object")) {
    return objectFactoryHasCapturedMutable(method, node.arguments, boundaries, source, protection, depth);
  }
  return false;
}

function arrayFactoryHasCapturedMutable(
  method: string,
  args: readonly (ESTree.Expression | ESTree.SpreadElement)[],
  boundaries: readonly Node[],
  source: Readonly<SourceCode>,
  depth: number,
): boolean {
  if (method === "of") return argsHaveCapturedMutable(args, boundaries, source, depth);
  if (method === "from" && args.length === 1) {
    const [iterable] = args;
    if (iterable === undefined || iterable.type === "SpreadElement") return false;
    const setNew = builtInNewCall(unwrapExpression(iterable), "Set", source);
    return setNew !== null
      ? setHasCapturedElement(setNew, boundaries, source, depth)
      : hasCapturedSpreadArray(iterable, boundaries, source, depth);
  }
  return false;
}

function objectFactoryHasCapturedMutable(
  method: string,
  args: readonly (ESTree.Expression | ESTree.SpreadElement)[],
  boundaries: readonly Node[],
  source: Readonly<SourceCode>,
  protection: Protection,
  depth: number,
): boolean {
  if (method === "fromEntries" && args.length === 1) {
    const [entriesArg] = args;
    if (entriesArg === undefined || entriesArg.type === "SpreadElement") return false;
    const mapNew = builtInNewCall(unwrapExpression(entriesArg), "Map", source);
    return mapNew !== null
      ? mapHasCapturedEntry(mapNew, boundaries, source, depth)
      : fromEntriesArgHasCaptured(entriesArg, boundaries, source, depth);
  }
  if (method === "assign" && args.length >= 1) {
    return objectAssignHasCapturedMutable(args, boundaries, source, protection, depth);
  }
  return false;
}

function fromEntriesArgHasCaptured(
  input: Node,
  boundaries: readonly Node[],
  source: Readonly<SourceCode>,
  depth: number,
): boolean {
  if (depth >= 12) return false;
  const node = unwrapExpression(input);
  if (node.type === "Identifier") {
    const initializer = stableLocalInitializer(source, node);
    if (initializer === null) return false;
    if (isInsideAnyRange(initializer.declaration, boundaries)) {
      return fromEntriesArgHasCaptured(initializer.value, boundaries, source, depth + 1);
    }
    if (bindingStatusAt(initializer.variable, node, source) === "abstain") return false;
    const arr = resolveArrayLiteral(initializer.value, source, depth + 1);
    return arr !== null && fromEntriesHasMutableValue(arr, source, depth + 1);
  }
  if (node.type !== "ArrayExpression") return false;
  return node.elements.some((element) => fromEntriesElementHasCaptured(element, boundaries, source, depth + 1));
}

function fromEntriesElementHasCaptured(
  element: ESTree.ArrayExpressionElement | null,
  boundaries: readonly Node[],
  source: Readonly<SourceCode>,
  depth: number,
): boolean {
  if (element === null) return false;
  if (element.type === "SpreadElement") return fromEntriesArgHasCaptured(element.argument, boundaries, source, depth);
  const unwrapped = unwrapExpression(element);
  if (unwrapped.type === "Identifier") {
    const initializer = stableLocalInitializer(source, unwrapped);
    if (initializer === null) return false;
    if (!isInsideAnyRange(initializer.declaration, boundaries)) {
      if (bindingStatusAt(initializer.variable, unwrapped, source) === "abstain") return false;
      const pair = resolveArrayLiteral(initializer.value, source, depth + 1);
      const val = pair?.elements[1];
      return val != null && val.type !== "SpreadElement" && hasMutableValue(val, source, "none", depth + 1);
    }
    return fromEntriesElementHasCaptured(initializer.value, boundaries, source, depth + 1);
  }
  if (unwrapped.type !== "ArrayExpression") return false;
  const val = unwrapped.elements[1];
  return val != null && val.type !== "SpreadElement" && hasCapturedMutable(val, boundaries, source, "none", depth + 1);
}

function objectAssignHasCapturedMutable(
  args: readonly (ESTree.Expression | ESTree.SpreadElement)[],
  boundaries: readonly Node[],
  source: Readonly<SourceCode>,
  protection: Protection,
  depth: number,
): boolean {
  const [target, ...rest] = args;
  if (target === undefined || target.type === "SpreadElement") return false;
  if (rest.length === 0) return hasCapturedMutable(target, boundaries, source, protection, depth);
  const unwrappedTarget = unwrapExpression(target);
  if (unwrappedTarget.type === "Identifier" && isOuterSpreadSource(unwrappedTarget, boundaries, source, depth) &&
    hasCapturedMutable(unwrappedTarget, boundaries, source, protection, depth)) {
    return true;
  }
  const merged = mergeAssignProperties(args, source, depth, boundaries);
  return [...merged.named.values(), ...merged.computed].some((entry) =>
    entry.fromOuterSpread
      ? hasMutableValue(entry.value, source, "none", depth + 1)
      : hasCapturedMutable(entry.value, boundaries, source, "none", depth + 1),
  );
}

function argsHaveCapturedMutable(
  args: readonly (ESTree.Expression | ESTree.SpreadElement)[],
  boundaries: readonly Node[],
  source: Readonly<SourceCode>,
  depth: number,
): boolean {
  return args.some((arg) =>
    arg.type === "SpreadElement"
      ? hasCapturedSpreadArray(arg.argument, boundaries, source, depth)
      : hasCapturedMutable(arg, boundaries, source, "none", depth),
  );
}

function identifierHasCapturedMutable(
  node: Identifier,
  boundaries: readonly Node[],
  source: Readonly<SourceCode>,
  protection: Protection,
  depth: number,
): boolean {
  const initializer = stableLocalInitializer(source, node);
  if (initializer === null) return false;
  if (isInsideAnyRange(initializer.declaration, boundaries)) {
    return hasCapturedMutable(initializer.value, boundaries, source, protection, depth + 1);
  }
  const status = bindingStatusAt(initializer.variable, node, source);
  if (status === "abstain") return false;
  const nextProtection = status === "shallow-frozen" ? shallowFreezeProtection(protection) : protection;
  return hasMutableValue(initializer.value, source, nextProtection, depth + 1);
}

function arrayHasCapturedMutable(
  node: ESTree.ArrayExpression,
  boundaries: readonly Node[],
  source: Readonly<SourceCode>,
  depth: number,
): boolean {
  return node.elements.some((element) => {
    if (element === null) return false;
    return element.type === "SpreadElement"
      ? hasCapturedSpreadArray(element.argument, boundaries, source, depth)
      : hasCapturedMutable(element, boundaries, source, "none", depth);
  });
}

function hasCapturedSpreadArray(
  input: Node,
  boundaries: readonly Node[],
  source: Readonly<SourceCode>,
  depth: number,
): boolean {
  if (depth >= 12) return false;
  const node = unwrapExpression(input);
  if (node.type === "Identifier") {
    const initializer = stableLocalInitializer(source, node);
    if (initializer === null) return false;
    if (isInsideAnyRange(initializer.declaration, boundaries)) {
      return hasCapturedSpreadArray(initializer.value, boundaries, source, depth + 1);
    }
    if (bindingStatusAt(initializer.variable, node, source) === "abstain") return false;
    const init = unwrapExpression(initializer.value);
    return init.type === "ArrayExpression" && arrayHasMutableElement(init, source, depth + 1);
  }
  return node.type === "ArrayExpression" && arrayHasCapturedMutable(node, boundaries, source, depth + 1);
}

function objectHasCapturedProperty(
  node: ESTree.ObjectExpression,
  boundaries: readonly Node[],
  source: Readonly<SourceCode>,
  depth: number,
): boolean {
  const effective = resolveObjectProperties(node, source, depth, boundaries, false);
  const check = (entry: ResolvedProperty): boolean =>
    entry.fromOuterSpread
      ? hasMutableValue(entry.value, source, "none", depth + 1)
      : hasCapturedMutable(entry.value, boundaries, source, "none", depth + 1);
  for (const entry of effective.named.values()) {
    if (check(entry)) return true;
  }
  return effective.computed.some(check);
}

function mapHasCapturedEntry(
  node: ESTree.NewExpression,
  boundaries: readonly Node[],
  source: Readonly<SourceCode>,
  depth: number,
): boolean {
  if (depth >= 12 || node.arguments.length === 0) return false;
  const [entriesArg] = node.arguments;
  if (entriesArg === undefined || entriesArg.type === "SpreadElement") return false;
  return mapArgHasCapturedEntry(entriesArg, boundaries, source, depth + 1);
}

function mapArgHasCapturedEntry(
  input: Node,
  boundaries: readonly Node[],
  source: Readonly<SourceCode>,
  depth: number,
): boolean {
  if (depth >= 12) return false;
  const node = unwrapExpression(input);
  if (node.type === "Identifier") {
    const initializer = stableLocalInitializer(source, node);
    if (initializer === null) return false;
    if (isInsideAnyRange(initializer.declaration, boundaries)) {
      return mapArgHasCapturedEntry(initializer.value, boundaries, source, depth + 1);
    }
    if (bindingStatusAt(initializer.variable, node, source) === "abstain") return false;
    const arr = resolveArrayLiteral(initializer.value, source, depth + 1);
    return arr !== null && mapEntryListHasMutable(arr, source, depth + 1);
  }
  if (node.type !== "ArrayExpression") return false;
  return node.elements.some((element) => mapEntryElementHasCaptured(element, boundaries, source, depth + 1));
}

function mapEntryElementHasCaptured(
  element: ESTree.ArrayExpressionElement | null,
  boundaries: readonly Node[],
  source: Readonly<SourceCode>,
  depth: number,
): boolean {
  if (element === null) return false;
  if (element.type === "SpreadElement") return mapArgHasCapturedEntry(element.argument, boundaries, source, depth);
  const unwrapped = unwrapExpression(element);
  if (unwrapped.type === "Identifier") {
    const initializer = stableLocalInitializer(source, unwrapped);
    if (initializer === null) return false;
    if (!isInsideAnyRange(initializer.declaration, boundaries)) {
      if (bindingStatusAt(initializer.variable, unwrapped, source) === "abstain") return false;
      const pair = resolveArrayLiteral(initializer.value, source, depth + 1);
      return pair !== null && pairHasMutable(pair, source, depth + 1);
    }
    return mapEntryElementHasCaptured(initializer.value, boundaries, source, depth + 1);
  }
  if (unwrapped.type !== "ArrayExpression") return false;
  const [key, value] = unwrapped.elements;
  return (key != null && key.type !== "SpreadElement" && hasCapturedMutable(key, boundaries, source, "none", depth + 1)) ||
    (value != null && value.type !== "SpreadElement" && hasCapturedMutable(value, boundaries, source, "none", depth + 1));
}

function setHasCapturedElement(
  node: ESTree.NewExpression,
  boundaries: readonly Node[],
  source: Readonly<SourceCode>,
  depth: number,
): boolean {
  if (depth >= 12 || node.arguments.length === 0) return false;
  const [itemsArg] = node.arguments;
  if (itemsArg === undefined || itemsArg.type === "SpreadElement") return false;
  return hasCapturedSpreadArray(itemsArg, boundaries, source, depth + 1);
}

function hasMutableValue(
  input: Node,
  source: Readonly<SourceCode>,
  protection: Protection,
  depth: number,
): boolean {
  if (depth >= 12) return false;
  const node = unwrapExpression(input);
  if (node.type === "Identifier") {
    return identifierHasMutableValue(node, source, protection, depth);
  }
  const frozenArg = objectFreezeTarget(node, source);
  if (frozenArg !== null) {
    if (!isGlobalUnmutated(source, "Object")) return false;
    return hasMutableValue(frozenArg, source, shallowFreezeProtection(protection), depth + 1);
  }
  const clonedArg = structuredCloneTarget(node, source);
  if (clonedArg !== null) {
    return hasMutableValue(unwrapObjectFreeze(clonedArg, source), source, protection, depth + 1);
  }
  const assignSingle = singleArgObjectAssignTarget(node, source);
  if (assignSingle !== null) {
    return hasMutableValue(assignSingle, source, protection, depth + 1);
  }
  const branches = branchExpressions(node, source);
  if (branches !== null) {
    return branches.some((branch) => hasMutableValue(branch, source, protection, depth + 1));
  }
  return directValueIsMutable(node, source, protection, depth);
}

function identifierHasMutableValue(
  node: Identifier,
  source: Readonly<SourceCode>,
  protection: Protection,
  depth: number,
): boolean {
  const initializer = stableLocalInitializer(source, node);
  if (initializer === null) return false;
  const status = bindingStatusAt(initializer.variable, node, source);
  if (status === "abstain") return false;
  const nextProtection = status === "shallow-frozen" ? shallowFreezeProtection(protection) : protection;
  return hasMutableValue(initializer.value, source, nextProtection, depth + 1);
}

function directValueIsMutable(
  node: Node,
  source: Readonly<SourceCode>,
  protection: Protection,
  depth: number,
): boolean {
  if (isUnclonedMutableAt(node, source, protection === "shallow-frozen", depth)) return true;
  const mapNew = builtInNewCall(node, "Map", source);
  if (mapNew !== null) return protection !== "shallow-cloned" || mapHasMutableEntry(mapNew, source, depth + 1);
  const setNew = builtInNewCall(node, "Set", source);
  if (setNew !== null) return protection !== "shallow-cloned" || setHasMutableElement(setNew, source, depth + 1);
  if (node.type === "ArrayExpression") return protection === "none" || arrayHasMutableElement(node, source, depth + 1);
  if (node.type === "ObjectExpression") return protection === "none" || objectHasMutableProperty(node, source, depth + 1);
  if (isNullProtoObjectCreate(node, source)) return protection === "none";
  if (isContainerFactoryCall(node, source)) {
    return protection === "none" || factoryCallHasNestedMutable(node, source, protection === "shallow-frozen", depth + 1);
  }
  return false;
}

function isUnclonedMutableAt(
  node: Node,
  source: Readonly<SourceCode>,
  isFrozen: boolean,
  depth: number,
): boolean {
  if (isInternalSlotUncloned(node, source)) return true;
  if (node.type === "Literal" && "regex" in node) return !isFrozen;
  if (node.type !== "NewExpression") return false;
  const callee = unwrapExpression(node.callee);
  if (callee.type !== "Identifier" || isLocalShadowed(callee, source) || !isGlobalUnmutated(source, callee.name)) {
    return false;
  }
  if (callee.name === "RegExp") return !isFrozen;
  if (!ERROR_CONSTRUCTORS.has(callee.name)) return false;
  return !isFrozen || errorHasMutableCause(node, source, depth + 1);
}

function errorHasMutableCause(node: ESTree.NewExpression, source: Readonly<SourceCode>, depth: number): boolean {
  const optionsArg = node.arguments[1];
  if (optionsArg === undefined || optionsArg.type === "SpreadElement") return false;
  const optionsObj = resolveObjectLiteral(optionsArg, source, depth);
  if (optionsObj === null) return false;
  const cause = resolveObjectProperties(optionsObj, source, depth, null, false).named.get("cause");
  return cause !== undefined && hasMutableValue(cause.value, source, "none", depth + 1);
}

function shallowFreezeProtection(protection: Protection): Protection {
  return protection === "none" ? "shallow-frozen" : protection;
}

function branchExpressions(node: Node, source: Readonly<SourceCode>): readonly ESTree.Expression[] | null {
  if (node.type === "ConditionalExpression") {
    const truthy = staticBooleanTruthiness(node.test, source, 0);
    if (truthy !== null) return [truthy ? node.consequent : node.alternate];
    return [node.consequent, node.alternate];
  }
  if (node.type === "LogicalExpression" && (node.operator === "??" || node.operator === "||" || node.operator === "&&")) {
    return logicalBranches(node, source);
  }
  return null;
}

function logicalBranches(
  node: ESTree.LogicalExpression,
  source: Readonly<SourceCode>,
): readonly ESTree.Expression[] {
  switch (node.operator) {
    case "&&":
      return staticBooleanTruthiness(node.left, source, 0) === false ? [] : [node.right];
    case "??": {
      const nullish = staticNullishness(node.left, source, 0);
      if (nullish === true) return [node.right];
      if (nullish === false) return [node.left];
      return [node.left, node.right];
    }
    case "||": {
      const truthy = staticBooleanTruthiness(node.left, source, 0);
      if (truthy === true) return [node.left];
      if (truthy === false) return [node.right];
      return [node.left, node.right];
    }
  }
}

function staticNullishness(input: Node, source: Readonly<SourceCode>, depth: number): boolean | null {
  if (depth >= 8) return null;
  const node = unwrapExpression(input);
  const primitive = staticPrimitiveValue(node, source, depth);
  if (primitive !== undefined) return primitive.value === null || primitive.value === undefined;
  if (node.type === "Literal") return false;
  if (node.type === "Identifier") {
    const init = stableLocalInitializer(source, node);
    return init === null ? null : staticNullishness(init.value, source, depth + 1);
  }
  if (node.type === "UnaryExpression") return node.operator === "void";
  if (node.type === "BinaryExpression" || node.type === "TemplateLiteral" ||
    node.type === "ArrayExpression" || node.type === "ObjectExpression" || node.type === "NewExpression") {
    return false;
  }
  return null;
}

function staticBooleanTruthiness(input: Node, source: Readonly<SourceCode>, depth: number): boolean | null {
  if (depth >= 8) return null;
  const node = unwrapExpression(input);
  if (node.type === "Literal" && "regex" in node) return true;
  if (node.type === "UnaryExpression" && node.operator === "!") {
    const inner = staticBooleanTruthiness(node.argument, source, depth + 1);
    return inner === null ? null : !inner;
  }
  if (node.type === "UnaryExpression" && node.operator === "void") return false;
  const primitive = staticPrimitiveValue(node, source, depth);
  if (primitive !== undefined) return Boolean(primitive.value);
  return null;
}

function staticPrimitiveValue(
  input: Node,
  source: Readonly<SourceCode>,
  depth: number,
): { readonly value: StaticPrimitive } | undefined {
  if (depth >= 8) return undefined;
  const node = unwrapExpression(input);
  if (node.type === "Literal" && !("regex" in node)) {
    return { value: node.value };
  }
  if (node.type === "Identifier") {
    if (node.name === "undefined" && !isLocalShadowed(node, source)) return { value: undefined };
    if (node.name === "NaN" && !isLocalShadowed(node, source)) return { value: Number.NaN };
    const init = stableLocalInitializer(source, node);
    return init === null ? undefined : staticPrimitiveValue(init.value, source, depth + 1);
  }
  if (node.type === "TemplateLiteral" && node.expressions.length === 0) {
    return { value: node.quasis[0]?.value.cooked ?? "" };
  }
  return staticCompoundPrimitive(node, source, depth + 1);
}

function staticCompoundPrimitive(
  node: Node,
  source: Readonly<SourceCode>,
  depth: number,
): { readonly value: StaticPrimitive } | undefined {
  if (node.type === "UnaryExpression") return staticUnaryPrimitive(node, source, depth);
  if (node.type === "BinaryExpression" && node.left.type !== "PrivateIdentifier") {
    return staticBinaryPrimitive(node.operator, node.left, node.right, source, depth);
  }
  if (node.type === "LogicalExpression") return staticLogicalPrimitive(node, source, depth);
  if (node.type === "ConditionalExpression") {
    const truthy = staticBooleanTruthiness(node.test, source, depth);
    return truthy === null ? undefined : staticPrimitiveValue(truthy ? node.consequent : node.alternate, source, depth);
  }
  return undefined;
}

function staticLogicalPrimitive(
  node: ESTree.LogicalExpression,
  source: Readonly<SourceCode>,
  depth: number,
): { readonly value: StaticPrimitive } | undefined {
  const left = staticPrimitiveValue(node.left, source, depth);
  if (left === undefined) return undefined;
  switch (node.operator) {
    case "&&":
      return left.value ? staticPrimitiveValue(node.right, source, depth) : left;
    case "||":
      return left.value ? left : staticPrimitiveValue(node.right, source, depth);
    case "??":
      return left.value === null || left.value === undefined
        ? staticPrimitiveValue(node.right, source, depth)
        : left;
  }
}

function staticUnaryPrimitive(
  node: ESTree.UnaryExpression,
  source: Readonly<SourceCode>,
  depth: number,
): { readonly value: StaticPrimitive } | undefined {
  const arg = staticPrimitiveValue(node.argument, source, depth);
  if (arg === undefined) return undefined;
  if (node.operator === "!") return { value: !arg.value };
  if (node.operator === "-" && typeof arg.value === "number") return { value: -arg.value };
  if (node.operator === "+" && typeof arg.value === "number") return { value: +arg.value };
  return undefined;
}

function staticBinaryPrimitive(
  operator: ESTree.BinaryExpression["operator"],
  leftNode: Node,
  rightNode: Node,
  source: Readonly<SourceCode>,
  depth: number,
): { readonly value: StaticPrimitive } | undefined {
  const left = staticPrimitiveValue(leftNode, source, depth);
  const right = staticPrimitiveValue(rightNode, source, depth);
  if (left === undefined || right === undefined) return undefined;
  switch (operator) {
    case "+": return staticAddPrimitive(left.value, right.value);
    case "===": return { value: left.value === right.value };
    case "!==": return { value: left.value !== right.value };
    default:
      return typeof left.value === "number" && typeof right.value === "number"
        ? staticNumericBinary(operator, left.value, right.value)
        : undefined;
  }
}

function staticAddPrimitive(
  left: StaticPrimitive,
  right: StaticPrimitive,
): { readonly value: StaticPrimitive } | undefined {
  if (typeof left === "string" || typeof right === "string") {
    return { value: `${String(left)}${String(right)}` };
  }
  switch (typeof left) {
    case "number": return typeof right === "number" ? { value: left + right } : undefined;
    case "bigint": return typeof right === "bigint" ? { value: left + right } : undefined;
    default: return undefined;
  }
}

function staticNumericBinary(
  operator: ESTree.BinaryExpression["operator"],
  left: number,
  right: number,
): { readonly value: StaticPrimitive } | undefined {
  switch (operator) {
    case "-": return { value: left - right };
    case "*": return { value: left * right };
    case "/": return { value: left / right };
    case "%": return { value: left % right };
    case "**": return { value: left ** right };
    case "<": return { value: left < right };
    case "<=": return { value: left <= right };
    case ">": return { value: left > right };
    case ">=": return { value: left >= right };
    default: return undefined;
  }
}

function argsHaveMutableValue(
  args: readonly (ESTree.Expression | ESTree.SpreadElement)[],
  source: Readonly<SourceCode>,
  depth: number,
): boolean {
  if (depth >= 12) return false;
  for (const arg of args) {
    if (arg.type === "SpreadElement") {
      const spreadArr = resolveArrayLiteral(arg.argument, source, depth + 1);
      if (spreadArr !== null && arrayHasMutableElement(spreadArr, source, depth + 1)) return true;
      continue;
    }
    if (hasMutableValue(arg, source, "none", depth + 1)) return true;
  }
  return false;
}

function arrayHasMutableElement(node: ESTree.ArrayExpression, source: Readonly<SourceCode>, depth: number): boolean {
  if (depth >= 12) return false;
  for (const element of node.elements) {
    if (element === null) continue;
    if (element.type === "SpreadElement") {
      const spreadSource = resolveArrayLiteral(element.argument, source, depth + 1);
      if (spreadSource !== null && arrayHasMutableElement(spreadSource, source, depth + 1)) return true;
      continue;
    }
    if (hasMutableValue(element, source, "none", depth + 1)) return true;
  }
  return false;
}

function objectHasMutableProperty(node: ESTree.ObjectExpression, source: Readonly<SourceCode>, depth: number): boolean {
  if (depth >= 12) return false;
  const effective = resolveObjectProperties(node, source, depth, null, false);
  for (const entry of effective.named.values()) {
    if (hasMutableValue(entry.value, source, "none", depth + 1)) return true;
  }
  return effective.computed.some((entry) => hasMutableValue(entry.value, source, "none", depth + 1));
}

function mapHasMutableEntry(node: ESTree.NewExpression, source: Readonly<SourceCode>, depth: number): boolean {
  if (depth >= 12 || node.arguments.length === 0) return false;
  const [entriesArg] = node.arguments;
  if (entriesArg === undefined || entriesArg.type === "SpreadElement") return false;
  const entries = resolveArrayLiteral(entriesArg, source, depth + 1);
  return entries !== null && mapEntryListHasMutable(entries, source, depth + 1);
}

function mapEntryListHasMutable(entries: ESTree.ArrayExpression, source: Readonly<SourceCode>, depth: number): boolean {
  if (depth >= 12) return false;
  for (const element of entries.elements) {
    if (element === null) continue;
    if (element.type === "SpreadElement") {
      const nested = resolveArrayLiteral(element.argument, source, depth + 1);
      if (nested !== null && mapEntryListHasMutable(nested, source, depth + 1)) return true;
      continue;
    }
    const pair = resolveArrayLiteral(element, source, depth + 1);
    if (pair !== null && pairHasMutable(pair, source, depth + 1)) return true;
  }
  return false;
}

function pairHasMutable(pair: ESTree.ArrayExpression, source: Readonly<SourceCode>, depth: number): boolean {
  const [key, value] = pair.elements;
  return (key != null && key.type !== "SpreadElement" && hasMutableValue(key, source, "none", depth)) ||
    (value != null && value.type !== "SpreadElement" && hasMutableValue(value, source, "none", depth));
}

function setHasMutableElement(node: ESTree.NewExpression, source: Readonly<SourceCode>, depth: number): boolean {
  if (depth >= 12 || node.arguments.length === 0) return false;
  const [itemsArg] = node.arguments;
  if (itemsArg === undefined || itemsArg.type === "SpreadElement") return false;
  const items = resolveArrayLiteral(itemsArg, source, depth + 1);
  return items !== null && arrayHasMutableElement(items, source, depth + 1);
}

function resolveObjectProperties(
  node: ESTree.ObjectExpression,
  source: Readonly<SourceCode>,
  depth: number,
  boundaries: readonly Node[] | null,
  fromOuterSpread: boolean,
): ResolvedObjectProperties {
  const named = new Map<string, ResolvedProperty>();
  const computed: ResolvedProperty[] = [];
  if (depth >= 12) return { named, computed };
  for (const property of node.properties) {
    if (property.type === "SpreadElement") {
      const spreadObj = resolveObjectLiteral(property.argument, source, depth + 1);
      if (spreadObj === null) {
        // An opaque later spread can overwrite earlier properties with primitive values.
        named.clear();
        continue;
      }
      const nextOuter = fromOuterSpread || isOuterSpreadSource(property.argument, boundaries, source, depth + 1);
      const nested = resolveObjectProperties(spreadObj, source, depth + 1, boundaries, nextOuter);
      for (const [key, entry] of nested.named) named.set(key, entry);
      computed.push(...nested.computed);
      continue;
    }
    if (property.kind !== "init" || property.method) continue;
    const key = property.computed ? staticPropertyName(property, source) : getPropertyName(property);
    if (key === null) {
      computed.push({ value: property.value, fromOuterSpread });
    } else if (property.computed || key !== "__proto__") {
      named.set(key, { value: property.value, fromOuterSpread });
    }
  }
  return { named, computed };
}

function isOuterSpreadSource(
  input: Node,
  boundaries: readonly Node[] | null,
  source: Readonly<SourceCode>,
  depth: number,
): boolean {
  if (boundaries === null || depth >= 12) return boundaries === null;
  const node = unwrapExpression(input);
  const frozenArg = objectFreezeTarget(node, source);
  if (frozenArg !== null) return isOuterSpreadSource(frozenArg, boundaries, source, depth + 1);
  if (node.type !== "Identifier") return false;
  const initializer = stableLocalInitializer(source, node);
  if (initializer === null) return false;
  return isInsideAnyRange(initializer.declaration, boundaries)
    ? isOuterSpreadSource(initializer.value, boundaries, source, depth + 1)
    : true;
}

function resolveIterableArray(input: Node, source: Readonly<SourceCode>, depth: number): ESTree.ArrayExpression | null {
  const direct = resolveArrayLiteral(input, source, depth);
  if (direct !== null) return direct;
  const node = unwrapExpression(input);
  const setNew = builtInNewCall(node, "Set", source);
  if (setNew === null || setNew.arguments.length === 0) return null;
  const [items] = setNew.arguments;
  return items !== undefined && items.type !== "SpreadElement" ? resolveArrayLiteral(items, source, depth + 1) : null;
}

function resolveEntriesArray(input: Node, source: Readonly<SourceCode>, depth: number): ESTree.ArrayExpression | null {
  const direct = resolveArrayLiteral(input, source, depth);
  if (direct !== null) return direct;
  const node = unwrapExpression(input);
  const mapNew = builtInNewCall(node, "Map", source);
  if (mapNew === null || mapNew.arguments.length === 0) return null;
  const [entries] = mapNew.arguments;
  return entries !== undefined && entries.type !== "SpreadElement"
    ? resolveArrayLiteral(entries, source, depth + 1)
    : null;
}

function resolveArrayLiteral(input: Node, source: Readonly<SourceCode>, depth: number): ESTree.ArrayExpression | null {
  if (depth >= 12) return null;
  const node = unwrapExpression(input);
  if (node.type === "ArrayExpression") return node;
  const frozenArg = objectFreezeTarget(node, source);
  if (frozenArg !== null) {
    return isGlobalUnmutated(source, "Object") ? resolveArrayLiteral(frozenArg, source, depth + 1) : null;
  }
  if (node.type !== "Identifier") return null;
  const initializer = stableLocalInitializer(source, node);
  if (initializer === null || bindingStatusAt(initializer.variable, node, source) === "abstain") return null;
  return resolveArrayLiteral(initializer.value, source, depth + 1);
}

function resolveObjectLiteral(input: Node, source: Readonly<SourceCode>, depth: number): ESTree.ObjectExpression | null {
  if (depth >= 12) return null;
  const node = unwrapExpression(input);
  if (node.type === "ObjectExpression") return node;
  const frozenArg = objectFreezeTarget(node, source);
  if (frozenArg !== null) {
    return isGlobalUnmutated(source, "Object") ? resolveObjectLiteral(frozenArg, source, depth + 1) : null;
  }
  if (node.type !== "Identifier") return null;
  const initializer = stableLocalInitializer(source, node);
  if (initializer === null || bindingStatusAt(initializer.variable, node, source) === "abstain") return null;
  return resolveObjectLiteral(initializer.value, source, depth + 1);
}

function bindingStatusAt(binding: TsVariable, useNode: Node, source: Readonly<SourceCode>): BindingStatus {
  const summary = inspectBindingSummary(binding, source, 0);
  if (summary.abstain) return "abstain";
  const frozen = isFrozenAtUse(summary, useNode);
  return frozen && summary.mutated ? "abstain" : frozen ? "shallow-frozen" : "unfrozen";
}

function isFrozenAtUse(summary: BindingSummary, useNode: Node): boolean {
  if (summary.freezeStmts.length === 0 || summary.declStmt === null) return false;
  const declBlock = parentOf(summary.declStmt);
  if (declBlock?.type !== "Program" && declBlock?.type !== "BlockStatement") return false;
  const declIndex = declBlock.body.findIndex((stmt) => stmt === summary.declStmt);
  const useIndex = statementIndexInBlock(useNode, declBlock);
  if (declIndex === -1 || useIndex === -1) return false;
  return summary.freezeStmts.some((freezeStmt) => freezeProtectsUse(declBlock.body, declIndex, useIndex, freezeStmt));
}

function freezeProtectsUse(
  body: readonly ESTree.Statement[],
  declIndex: number,
  useIndex: number,
  freezeStmt: Node,
): boolean {
  const freezeIndex = body.findIndex((stmt) => stmt === freezeStmt);
  if (freezeIndex <= declIndex) return false;
  if (freezeIndex < useIndex) return true;
  if (freezeIndex === useIndex) return false;
  const useStmt = body[useIndex];
  if (useStmt === undefined || statementMayExitEarly(useStmt)) return false;
  for (let i = useIndex + 1; i < freezeIndex; i += 1) {
    const between = body[i];
    if (between !== undefined && (statementMayExitEarly(between) || statementHasCall(between))) return false;
  }
  return true;
}

function statementIndexInBlock(node: Node, block: ESTree.Program | ESTree.BlockStatement): number {
  for (let current: Node | null = node; current !== null; current = parentOf(current)) {
    if (parentOf(current) === block) {
      return block.body.findIndex((stmt) => stmt === current);
    }
  }
  return -1;
}

function inspectBindingSummary(binding: TsVariable, source: Readonly<SourceCode>, depth: number): BindingSummary {
  if (depth >= 12) return { abstain: true, mutated: false, declStmt: null, freezeStmts: [] };
  let cache = BINDING_SUMMARY_CACHE.get(source.ast);
  if (cache === undefined) {
    cache = new WeakMap();
    BINDING_SUMMARY_CACHE.set(source.ast, cache);
  }
  const known = cache.get(binding);
  if (known !== undefined) {
    return known === "visiting" ? { abstain: true, mutated: false, declStmt: null, freezeStmts: [] } : known;
  }
  cache.set(binding, "visiting");
  const summary = computeBindingSummary(binding, source, depth);
  cache.set(binding, summary);
  return summary;
}

function computeBindingSummary(binding: TsVariable, source: Readonly<SourceCode>, depth: number): BindingSummary {
  let mutated = false;
  const freezeStmts: Node[] = [];
  const declStmt = bindingDeclarationStatement(binding);
  for (const reference of binding.references) {
    if (!reference.isRead() || typeOnlyReference(reference)) continue;
    const outcome = classifyBindingReference(outerExpression(reference.identifier), declStmt, source, depth);
    if (outcome.kind === "abstain") return { abstain: true, mutated: false, declStmt, freezeStmts: [] };
    if (outcome.kind === "frozen") freezeStmts.push(...outcome.freezeStmts);
    else if (outcome.kind === "mutated") mutated = true;
  }
  return { abstain: false, mutated, declStmt, freezeStmts };
}

function bindingDeclarationStatement(binding: TsVariable): Node | null {
  const declarator = binding.defs[0]?.node;
  if (declarator === undefined) return null;
  const declaration = parentOf(declarator);
  if (declaration === null) return null;
  const container = parentOf(declaration);
  return container?.type === "ExportNamedDeclaration" ? container : declaration;
}

function classifyBindingReference(
  value: Node,
  declStmt: Node | null,
  source: Readonly<SourceCode>,
  depth: number,
): ReferenceOutcome {
  const parent = parentOf(value);
  if (parent === null) return { kind: "none" };
  if (parent.type === "CallExpression" && parent.arguments.some((arg) => arg === value)) {
    return classifyCallArgumentReference(parent, value, declStmt, source);
  }
  if (parent.type === "VariableDeclarator" && parent.init === value && parent.id.type === "Identifier") {
    return classifyAliasReference(parent, declStmt, source, depth);
  }
  if (parent.type === "MemberExpression" && parent.object === value) {
    return classifyMemberReference(parent);
  }
  return { kind: "none" };
}

function classifyCallArgumentReference(
  call: ESTree.CallExpression,
  value: Node,
  declStmt: Node | null,
  source: Readonly<SourceCode>,
): ReferenceOutcome {
  if (objectFreezeTarget(call, source) === value) {
    if (!isGlobalUnmutated(source, "Object")) return { kind: "abstain" };
    const freezeStmt = declStmt === null ? null : unconditionalFreezeInSameBlock(call, declStmt);
    return freezeStmt !== null ? { kind: "frozen", freezeStmts: [freezeStmt] } : { kind: "none" };
  }
  if (isObjectAssignReadOnlyUse(call, value, source) || isZodFallbackArgument(call, value, source)) {
    return { kind: "none" };
  }
  return { kind: "abstain" };
}

function isObjectAssignReadOnlyUse(
  call: ESTree.CallExpression,
  value: Node,
  source: Readonly<SourceCode>,
): boolean {
  if (call.optional || call.arguments.length < 1) return false;
  const callee = unwrapExpression(call.callee);
  if (callee.type !== "MemberExpression" || callee.optional || getPropertyName(callee) !== "assign") return false;
  const receiver = unwrapExpression(callee.object);
  if (receiver.type !== "Identifier" || receiver.name !== "Object" ||
    isLocalShadowed(receiver, source) || !isGlobalUnmutated(source, "Object")) {
    return false;
  }
  return call.arguments.length === 1 || call.arguments[0] !== value;
}

function unconditionalFreezeInSameBlock(call: ESTree.CallExpression, declStmt: Node): Node | null {
  const declBlock = parentOf(declStmt);
  if (declBlock?.type !== "Program" && declBlock?.type !== "BlockStatement") return null;
  const freezeStmt = unconditionalFreezeStatement(call);
  return freezeStmt !== null && parentOf(freezeStmt) === declBlock ? freezeStmt : null;
}

function unconditionalFreezeStatement(call: ESTree.CallExpression): Node | null {
  const outerCall = outerExpression(call);
  const parent = parentOf(outerCall);
  if (parent === null) return null;
  if (parent.type === "ExpressionStatement" && parent.expression === outerCall) return parent;
  if (parent.type === "UnaryExpression" && parent.operator === "void" && parent.argument === outerCall) {
    const unaryOuter = outerExpression(parent);
    const stmt = parentOf(unaryOuter);
    return stmt?.type === "ExpressionStatement" && stmt.expression === unaryOuter ? stmt : null;
  }
  if (parent.type === "VariableDeclarator" && parent.init === outerCall) {
    const varDecl = parentOf(parent);
    if (varDecl?.type !== "VariableDeclaration") return null;
    const container = parentOf(varDecl);
    return container?.type === "ExportNamedDeclaration" ? container : varDecl;
  }
  return null;
}

function statementMayExitEarly(stmt: Node): boolean {
  let exits = false;
  const visit = (node: Node): boolean => {
    if (node.type === "ArrowFunctionExpression" || node.type === "FunctionExpression" ||
      node.type === "FunctionDeclaration" || node.type === "ClassDeclaration" || node.type === "ClassExpression") {
      return false;
    }
    if (EARLY_EXIT_TYPES.has(node.type)) {
      exits = true;
      return true;
    }
    return forEachOwnAstChild(node, visit);
  };
  visit(stmt);
  return exits;
}

function statementHasCall(stmt: Node): boolean {
  let hasCall = false;
  const visit = (node: Node): boolean => {
    if (node.type === "ArrowFunctionExpression" || node.type === "FunctionExpression" ||
      node.type === "FunctionDeclaration" || node.type === "ClassDeclaration" || node.type === "ClassExpression") {
      return false;
    }
    if (node.type === "CallExpression") {
      hasCall = true;
      return true;
    }
    return forEachOwnAstChild(node, visit);
  };
  visit(stmt);
  return hasCall;
}

function classifyAliasReference(
  declarator: ESTree.VariableDeclarator,
  declStmt: Node | null,
  source: Readonly<SourceCode>,
  depth: number,
): ReferenceOutcome {
  if (declarator.id.type !== "Identifier") return { kind: "abstain" };
  const alias = findVariable(source.getScope(declarator.id), declarator.id.name);
  const decl = parentOf(declarator);
  if (alias === null || decl?.type !== "VariableDeclaration" ||
    (decl.kind !== "const" && decl.kind !== "let") || !stableValueBinding(alias)) {
    return { kind: "abstain" };
  }
  const summary = inspectBindingSummary(alias, source, depth + 1);
  if (summary.abstain) return { kind: "abstain" };
  if (summary.freezeStmts.length > 0 && declStmt !== null && summary.declStmt !== null &&
    parentOf(summary.declStmt) === parentOf(declStmt)) {
    return { kind: "frozen", freezeStmts: summary.freezeStmts };
  }
  return summary.mutated ? { kind: "mutated" } : { kind: "none" };
}

function classifyMemberReference(member: ESTree.MemberExpression): ReferenceOutcome {
  const memberOuter = outerExpression(member);
  const memberParent = parentOf(memberOuter);
  if (memberParent?.type === "CallExpression" && memberParent.arguments.some((arg) => arg === memberOuter)) {
    return { kind: "abstain" };
  }
  if (writtenMember(member) || (memberParent?.type === "CallExpression" && memberParent.callee === memberOuter)) {
    return { kind: "mutated" };
  }
  return { kind: "none" };
}

function isZodFallbackArgument(call: ESTree.CallExpression, value: Node, source: Readonly<SourceCode>): boolean {
  if (call.optional) return false;
  const factory = zod4Factory(call.callee, source);
  if ((factory === "catch" || factory === "default" || factory === "_default") &&
    call.arguments.length === 2 && call.arguments[1] === value) {
    return true;
  }
  const callee = unwrapExpression(call.callee);
  if (callee.type !== "MemberExpression" || callee.optional || call.arguments.length !== 1 || call.arguments[0] !== value) {
    return false;
  }
  const method = getPropertyName(callee);
  return (method === "catch" || method === "default") &&
    (isZodSchema(callee.object, source, 0, method === "catch") || isInZodSchemaPosition(outerExpression(call), source));
}

function isInZodSchemaPosition(top: Node, source: Readonly<SourceCode>): boolean {
  const parent = parentOf(top);
  if (parent === null) return false;
  if (parent.type === "Property" && parent.kind === "init" && !parent.method && parent.value === top) {
    return isZodObjectShape(parentOf(parent), source);
  }
  if (parent.type === "CallExpression" && !parent.optional) {
    return isZodSchemaCallArgument(parent, top, source);
  }
  if (parent.type === "ArrayExpression") {
    return isZodSchemaListElement(parent, source);
  }
  return isZodLazyReturn(top, parent, source);
}

function isZodSchemaListElement(array: ESTree.ArrayExpression, source: Readonly<SourceCode>): boolean {
  const outerArr = outerExpression(array);
  const listCall = parentOf(outerArr);
  if (listCall?.type !== "CallExpression" || listCall.optional) return false;
  const factory = zod4Factory(listCall.callee, source);
  if (factory === null || !SCHEMA_LIST_FACTORIES.has(factory)) return false;
  const listIndex = factory === "discriminatedUnion" ? 1 : 0;
  return listCall.arguments[listIndex] === outerArr;
}

function isZodLazyReturn(top: Node, parent: Node, source: Readonly<SourceCode>): boolean {
  let fn: Node | null = null;
  if (parent.type === "ArrowFunctionExpression" && parent.body === top) {
    fn = parent;
  } else if (parent.type === "ReturnStatement" && parent.argument === top) {
    const block = parentOf(parent);
    const owner = block?.type === "BlockStatement" ? parentOf(block) : null;
    if (owner?.type === "ArrowFunctionExpression" || owner?.type === "FunctionExpression") fn = owner;
  }
  if (fn === null) return false;
  const outerFn = outerExpression(fn);
  const call = parentOf(outerFn);
  return call?.type === "CallExpression" && !call.optional &&
    call.arguments[0] === outerFn && zod4Factory(call.callee, source) === "lazy";
}

function isZodSchemaCallArgument(call: ESTree.CallExpression, arg: Node, source: Readonly<SourceCode>): boolean {
  const factory = zod4Factory(call.callee, source);
  if (factory !== null) {
    if (SCHEMA_FIRST_ARG_FACTORIES.has(factory)) return call.arguments[0] === arg;
    if (SCHEMA_SECOND_ARG_FACTORIES.has(factory)) return call.arguments[1] === arg;
    if (SCHEMA_PAIR_ARG_FACTORIES.has(factory)) return call.arguments[0] === arg || call.arguments[1] === arg;
    return false;
  }
  const callee = unwrapExpression(call.callee);
  if (callee.type !== "MemberExpression" || callee.optional) return false;
  const method = getPropertyName(callee);
  return method !== null && SCHEMA_ARG_METHODS.has(method) &&
    call.arguments[0] === arg && isZodSchema(callee.object, source, 0, false);
}

function isZodObjectShape(node: Node | null, source: Readonly<SourceCode>): boolean {
  if (node?.type !== "ObjectExpression") return false;
  const outerObj = outerExpression(node);
  const call = parentOf(outerObj);
  if (call?.type !== "CallExpression" || call.optional || call.arguments[0] !== outerObj) return false;
  const factory = zod4Factory(call.callee, source);
  if (factory !== null && OBJECT_SHAPE_FACTORIES.has(factory)) return true;
  const callee = unwrapExpression(call.callee);
  if (callee.type !== "MemberExpression" || callee.optional) return false;
  const method = getPropertyName(callee);
  return method !== null && EXTENSION_METHODS.has(method) && isZodSchema(callee.object, source, 0, false);
}

function isZodSchema(input: Node, source: Readonly<SourceCode>, depth: number, allowWeakPipe: boolean): boolean {
  if (depth >= 16) return false;
  const node = unwrapExpression(input);
  if (node.type === "Identifier") {
    const initializer = stableLocalInitializer(source, node);
    return initializer !== null &&
      schemaBindingSafe(initializer.variable, source) &&
      isZodSchema(initializer.value, source, depth + 1, allowWeakPipe);
  }
  if (node.type === "MemberExpression" && !node.optional) {
    return isZodSchemaMember(node, source, depth, allowWeakPipe);
  }
  if (node.type !== "CallExpression" || node.optional) return false;
  return isZodSchemaCall(node, source, depth, allowWeakPipe);
}

function isZodSchemaMember(
  node: ESTree.MemberExpression,
  source: Readonly<SourceCode>,
  depth: number,
  allowWeakPipe: boolean,
): boolean {
  const prop = node.computed ? staticPropertyName(node, source) : getPropertyName(node);
  if (prop === "element") return isZodSchema(node.object, source, depth + 1, allowWeakPipe);
  const parentObj = unwrapExpression(node.object);
  if (parentObj.type === "MemberExpression" && !parentObj.optional &&
    getPropertyName(parentObj) === "shape" && isZodSchema(parentObj.object, source, depth + 1, allowWeakPipe)) {
    return true;
  }
  if (prop === null) return false;
  if (parentObj.type === "Identifier") {
    const init = stableLocalInitializer(source, parentObj);
    if (init === null || !schemaBindingSafe(init.variable, source)) return false;
  }
  const dict = resolveObjectLiteral(parentObj, source, depth + 1);
  if (dict === null) return false;
  const entry = resolveObjectProperties(dict, source, depth + 1, null, false).named.get(prop);
  return entry !== undefined && isZodSchema(entry.value, source, depth + 1, allowWeakPipe);
}

function isZodSchemaCall(
  node: ESTree.CallExpression,
  source: Readonly<SourceCode>,
  depth: number,
  allowWeakPipe: boolean,
): boolean {
  const factory = zod4Factory(node.callee, source);
  if (factory !== null) return SCHEMA_FACTORIES.has(factory);
  const callee = unwrapExpression(node.callee);
  if (callee.type === "Identifier") {
    const fn = resolveLocalFunction(callee, source);
    if (fn === null || fn.async || ("generator" in fn && fn.generator)) return false;
    const returns = returnedExpressions(fn);
    return returns.length > 0 && returns.every((ret) => isZodSchema(ret, source, depth + 1, allowWeakPipe));
  }
  if (callee.type !== "MemberExpression" || callee.optional) return false;
  const method = getPropertyName(callee);
  if (method === null || ALL_NON_SCHEMA_METHODS.has(method) || (method === "meta" && node.arguments.length === 0)) {
    return false;
  }
  if (method === "pipe" && allowWeakPipe) {
    const [target] = node.arguments;
    if (target !== undefined && target.type !== "SpreadElement" && isZodSchema(target, source, depth + 1, false)) {
      return true;
    }
  }
  return isZodSchema(callee.object, source, depth + 1, allowWeakPipe);
}

function schemaBindingSafe(binding: TsVariable, source: Readonly<SourceCode>): boolean {
  let cache = SCHEMA_SAFE_CACHE.get(source.ast);
  if (cache === undefined) {
    cache = new WeakMap();
    SCHEMA_SAFE_CACHE.set(source.ast, cache);
  }
  const known = cache.get(binding);
  if (known !== undefined) return known;
  cache.set(binding, false);
  const safe = binding.references.every((reference) => {
    if (!reference.isRead() || typeOnlyReference(reference)) return true;
    const value = outerExpression(reference.identifier);
    if (isMutatedTargetArgument(value, source)) return false;
    const parent = parentOf(value);
    return !(parent?.type === "MemberExpression" && parent.object === value && writtenMember(parent));
  });
  cache.set(binding, safe);
  return safe;
}

function isInternalSlotUncloned(node: Node, source: Readonly<SourceCode>): boolean {
  if (node.type === "NewExpression") {
    const callee = unwrapExpression(node.callee);
    if (callee.type !== "Identifier" || !INTERNAL_SLOT_CONSTRUCTORS.has(callee.name) || isLocalShadowed(callee, source)) {
      return false;
    }
    return isGlobalUnmutated(source, callee.name);
  }
  if (node.type !== "CallExpression" || node.optional) return false;
  const callee = unwrapExpression(node.callee);
  if (callee.type !== "MemberExpression" || callee.optional) return false;
  const receiver = unwrapExpression(callee.object);
  const method = getPropertyName(callee);
  if (receiver.type !== "Identifier" || method === null) return false;
  if (TYPED_ARRAY_CONSTRUCTORS.has(receiver.name) && (method === "from" || method === "of")) {
    return !isLocalShadowed(receiver, source) && isGlobalUnmutated(source, receiver.name);
  }
  if (receiver.name === "Buffer" && BUFFER_FACTORY_METHODS.has(method)) {
    return !isLocalShadowed(receiver, source) && isGlobalUnmutated(source, "Buffer");
  }
  return false;
}

function builtInNewCall(
  node: Node,
  name: "Array" | "Map" | "Object" | "Set",
  source: Readonly<SourceCode>,
): ESTree.NewExpression | null {
  if (node.type !== "NewExpression") return null;
  const callee = unwrapExpression(node.callee);
  return callee.type === "Identifier" && callee.name === name &&
    !isLocalShadowed(callee, source) && isGlobalUnmutated(source, name)
    ? node
    : null;
}

function singleArgObjectAssignTarget(node: Node, source: Readonly<SourceCode>): ESTree.Expression | null {
  if (node.type !== "CallExpression" || node.optional || node.arguments.length !== 1) return null;
  const [arg] = node.arguments;
  if (arg === undefined || arg.type === "SpreadElement") return null;
  const callee = unwrapExpression(node.callee);
  if (callee.type !== "MemberExpression" || callee.optional || getPropertyName(callee) !== "assign") return null;
  const receiver = unwrapExpression(callee.object);
  return receiver.type === "Identifier" && receiver.name === "Object" &&
    !isLocalShadowed(receiver, source) && isGlobalUnmutated(source, "Object")
    ? arg
    : null;
}

function objectFreezeTarget(node: Node, source: Readonly<SourceCode>): ESTree.Expression | null {
  if (node.type !== "CallExpression" || node.optional || node.arguments.length !== 1) return null;
  const [arg] = node.arguments;
  if (arg === undefined || arg.type === "SpreadElement") return null;
  const callee = unwrapExpression(node.callee);
  if (callee.type !== "MemberExpression" || callee.optional || getPropertyName(callee) !== "freeze") return null;
  const receiver = unwrapExpression(callee.object);
  return receiver.type === "Identifier" && receiver.name === "Object" && !isLocalShadowed(receiver, source)
    ? arg
    : null;
}

function unwrapObjectFreeze(input: Node, source: Readonly<SourceCode>): Node {
  let current = unwrapExpression(input);
  for (;;) {
    const frozen = objectFreezeTarget(current, source);
    if (frozen === null || !isGlobalUnmutated(source, "Object")) return current;
    current = unwrapExpression(frozen);
  }
}

function structuredCloneTarget(node: Node, source: Readonly<SourceCode>): ESTree.Expression | null {
  if (node.type !== "CallExpression" || node.optional || node.arguments.length < 1) return null;
  const [arg] = node.arguments;
  if (arg === undefined || arg.type === "SpreadElement") return null;
  const callee = unwrapExpression(node.callee);
  return callee.type === "Identifier" && callee.name === "structuredClone" &&
    !isLocalShadowed(callee, source) && isGlobalUnmutated(source, "structuredClone")
    ? arg
    : null;
}

function isNullProtoObjectCreate(node: Node, source: Readonly<SourceCode>): boolean {
  if (node.type !== "CallExpression" || node.optional || node.arguments.length !== 1) return false;
  const callee = unwrapExpression(node.callee);
  if (callee.type !== "MemberExpression" || callee.optional || getPropertyName(callee) !== "create") return false;
  const receiver = unwrapExpression(callee.object);
  if (receiver.type !== "Identifier" || receiver.name !== "Object" || isLocalShadowed(receiver, source)) return false;
  const [proto] = node.arguments;
  const unwrapped = proto !== undefined && proto.type !== "SpreadElement" ? unwrapExpression(proto) : null;
  return unwrapped?.type === "Literal" && unwrapped.value === null && isGlobalUnmutated(source, "Object");
}

function isContainerFactoryCall(node: Node, source: Readonly<SourceCode>): boolean {
  if (builtInNewCall(node, "Array", source) !== null || builtInNewCall(node, "Object", source) !== null) return true;
  if (node.type !== "CallExpression" || node.optional) return false;
  const callee = unwrapExpression(node.callee);
  if (callee.type !== "MemberExpression" || callee.optional) return false;
  const receiver = unwrapExpression(callee.object);
  if (receiver.type !== "Identifier") return false;
  const method = getPropertyName(callee);
  if (receiver.name === "Array" && (method === "from" || method === "of")) {
    return !isLocalShadowed(receiver, source) && isGlobalUnmutated(source, "Array");
  }
  if (receiver.name === "Object" && (method === "fromEntries" || (method === "assign" && node.arguments.length >= 2))) {
    return !isLocalShadowed(receiver, source) && isGlobalUnmutated(source, "Object");
  }
  return false;
}

function resolveLocalFunction(identifier: Identifier, source: Readonly<SourceCode>): FactoryNode | null {
  const variable = findVariable(source.getScope(identifier), identifier.name);
  if (variable === null || variable.defs.length !== 1 || !stableValueBinding(variable)) return null;
  const definition = variable.defs[0]?.node;
  if (definition?.type === "FunctionDeclaration") return definition;
  const init = stableLocalInitializer(source, identifier)?.value;
  if (init === undefined) return null;
  const unwrapped = unwrapExpression(init);
  return unwrapped.type === "ArrowFunctionExpression" || unwrapped.type === "FunctionExpression" ? unwrapped : null;
}

function stableLocalInitializer(source: Readonly<SourceCode>, identifier: Identifier): LocalInitializer | null {
  const variable = findVariable(source.getScope(identifier), identifier.name);
  if (variable === null) return null;
  let cache = LOCAL_INIT_CACHE.get(source.ast);
  if (cache === undefined) {
    cache = new WeakMap();
    LOCAL_INIT_CACHE.set(source.ast, cache);
  }
  const cached = cache.get(variable);
  if (cached !== undefined) {
    return cached !== null && cached.declaration.range[1] < identifier.range[0] ? cached : null;
  }
  const declaration = variable.defs[0]?.node;
  const declStmt = declaration === undefined ? null : parentOf(declaration);
  if (variable.defs.length !== 1 || declaration?.type !== "VariableDeclarator" ||
    declaration.id.type !== "Identifier" || declaration.init === null ||
    declStmt?.type !== "VariableDeclaration" || (declStmt.kind !== "const" && declStmt.kind !== "let") ||
    !stableValueBinding(variable)) {
    cache.set(variable, null);
    return null;
  }
  const result: LocalInitializer = { variable, declaration, value: declaration.init };
  cache.set(variable, result);
  return declaration.range[1] < identifier.range[0] ? result : null;
}

function isInsideAnyRange(inner: Node, containers: readonly Node[]): boolean {
  return containers.some((outer) => inner.range[0] >= outer.range[0] && inner.range[1] <= outer.range[1]);
}

function isLocalShadowed(identifier: Identifier, source: Readonly<SourceCode>): boolean {
  return Boolean(findVariable(source.getScope(identifier), identifier.name)?.defs.length);
}

function isGlobalUnmutated(source: Readonly<SourceCode>, name: string): boolean {
  let cache = GLOBAL_MUTATED_CACHE.get(source.ast);
  if (cache === undefined) {
    cache = new Map();
    GLOBAL_MUTATED_CACHE.set(source.ast, cache);
  }
  const cached = cache.get(name);
  if (cached !== undefined) return cached;
  const unmutated = source.scopeManager.scopes.every((scope) =>
    scope.references.every((rawReference) => {
      const reference = tsReference(rawReference);
      if (typeOnlyReference(reference)) return true;
      const id = reference.identifier;
      if (isLocalShadowed(id, source)) return true;
      if (id.name === name) {
        if (reference.isWrite()) return false;
        const value = outerExpression(id);
        if (isMutatedTargetArgument(value, source)) return false;
        const member = parentOf(value);
        return !(member?.type === "MemberExpression" && member.object === value && writtenMember(member));
      }
      if (!GLOBAL_OBJECT_NAMES.has(id.name)) return true;
      const value = outerExpression(id);
      const member = parentOf(value);
      if (member?.type !== "MemberExpression" || member.object !== value) return true;
      const key = staticPropertyName(member, source);
      return !(key === name && writtenMember(member));
    }),
  );
  cache.set(name, unmutated);
  return unmutated;
}

function isMutatedTargetArgument(value: Node, source: Readonly<SourceCode>): boolean {
  const parent = parentOf(value);
  if (parent?.type !== "CallExpression" || parent.optional || parent.arguments[0] !== value) return false;
  const callee = unwrapExpression(parent.callee);
  if (callee.type !== "MemberExpression" || callee.optional) return false;
  const receiver = unwrapExpression(callee.object);
  if (receiver.type !== "Identifier" || isLocalShadowed(receiver, source)) return false;
  const method = getPropertyName(callee);
  if (method === null) return false;
  return (receiver.name === "Object" && MUTATOR_OBJECT_METHODS.has(method)) ||
    (receiver.name === "Reflect" && MUTATOR_REFLECT_METHODS.has(method));
}

function zod4Factory(input: Node, source: Readonly<SourceCode>): string | null {
  return zod4MemberPath(input, source, 0);
}

function zod4MemberPath(input: Node, source: Readonly<SourceCode>, depth: number): string | null {
  if (depth >= 8) return null;
  const callee = unwrapExpression(input);
  if (callee.type === "Identifier") return zod4ImportName(callee, source, depth);
  if (callee.type !== "MemberExpression" || callee.optional) return null;
  const method = getPropertyName(callee);
  if (method === null) return null;
  const receiver = zod4MemberPath(callee.object, source, depth + 1);
  if (receiver === "z") return method;
  return receiver !== null && NAMESPACED_FACTORIES.has(receiver) ? `${receiver}.${method}` : null;
}

function zod4ImportName(input: Node, source: Readonly<SourceCode>, depth: number): string | null {
  if (depth >= 8) return null;
  const identifier = unwrapExpression(input);
  if (identifier.type !== "Identifier") return null;
  const binding = findVariable(source.getScope(identifier), identifier.name);
  const definition = binding?.defs[0];
  if (binding?.defs.length !== 1 || definition === undefined || !stableValueBinding(binding)) return null;
  const defNode = definition.node;
  const declaration = parentOf(defNode);
  if (declaration?.type === "ImportDeclaration") {
    return resolveImportDeclarationName(declaration, defNode);
  }
  if (defNode.type === "VariableDeclarator" && defNode.init !== null && defNode.range[1] < identifier.range[0]) {
    const declStmt = parentOf(defNode);
    if (declStmt?.type !== "VariableDeclaration" || (declStmt.kind !== "const" && declStmt.kind !== "let")) return null;
    return resolveZodLocalAlias(defNode, definition.name, source, depth);
  }
  return null;
}

function resolveImportDeclarationName(declaration: ESTree.ImportDeclaration, defNode: Node): string | null {
  if (declaration.importKind === "type") return null;
  const specifier = declaration.source.value;
  if (specifier === ZOD_REEXPORT) {
    const exported = defNode.type === "ImportSpecifier" && defNode.importKind !== "type"
      ? importSpecifierName(defNode)
      : null;
    return exported === "z" ? exported : null;
  }
  if (!isZod4Module(specifier)) return null;
  if (defNode.type === "ImportDefaultSpecifier" || defNode.type === "ImportNamespaceSpecifier") return "z";
  if (defNode.type !== "ImportSpecifier" || defNode.importKind === "type") return null;
  const imported = importSpecifierName(defNode);
  return imported === "default" ? "z" : imported;
}

function resolveZodLocalAlias(
  declarator: ESTree.VariableDeclarator,
  defName: Node,
  source: Readonly<SourceCode>,
  depth: number,
): string | null {
  if (declarator.init === null) return null;
  if (declarator.id.type === "Identifier") {
    return zod4MemberPath(declarator.init, source, depth + 1);
  }
  if (declarator.id.type !== "ObjectPattern") return null;
  const base = zod4MemberPath(declarator.init, source, depth + 1);
  if (base === null) return null;
  const path = findBindingPropertyPath(declarator.id, defName);
  if (path === null) return null;
  return combineZodPath(base, path);
}

function findBindingPropertyPath(pattern: ESTree.ObjectPattern, target: Node): readonly string[] | null {
  for (const prop of pattern.properties) {
    if (prop.type !== "Property") continue;
    const key = prop.computed ? staticScalarKey(prop.key) : getPropertyName(prop);
    if (key === null) continue;
    if (prop.value === target) return [key];
    if (prop.value.type === "ObjectPattern") {
      const nested = findBindingPropertyPath(prop.value, target);
      if (nested !== null) return [key, ...nested];
    }
  }
  return null;
}

function combineZodPath(base: string, path: readonly string[]): string | null {
  const [first, second, extra] = path;
  if (first === undefined || extra !== undefined) return null;
  if (base === "z") {
    if (second === undefined) return first;
    return NAMESPACED_FACTORIES.has(first) ? `${first}.${second}` : null;
  }
  return second === undefined && NAMESPACED_FACTORIES.has(base) ? `${base}.${first}` : null;
}

function isZod4Module(specifier: string): boolean {
  return specifier === ZOD_REEXPORT || (isZodModule(specifier) && !ZOD_V3_RE.test(specifier));
}

export default defineRule({
  meta: {
    type: "problem",
    docs: { description: SUMMARY, url: docsUrl(NAME) },
    schema: [],
    messages: {
      sharedMutableCatch:
        "This Zod catch fallback reuses a mutable reference across parses without cloning, so mutating one parsed result corrupts later parses. Pass a factory returning a fresh value, such as () => [] or () => ({ ... }) (annotate the factory return type or literal fields if TypeScript widens tuples or literal unions).",
      sharedMutableCatchFactory:
        "This Zod catch factory returns a captured mutable reference, so mutating one parsed result corrupts later parses. Allocate and return a fresh value inside the factory, such as () => [] or () => ({ ... }) (annotate the factory return type or literal fields if TypeScript widens tuples or literal unions).",
      sharedMutableDefaultNested:
        "Zod 4 defaults only shallow-clone top-level plain objects, arrays, Maps, and Sets, so nested mutable values are shared across parses and mutating one result corrupts later parses. Pass a factory returning a fresh value, such as () => ({ ... }) (annotate the factory return type or literal fields if TypeScript widens tuples or literal unions).",
      sharedMutableDefaultUncloned:
        "Zod 4 defaults do not clone Date, URL, URLSearchParams, RegExp, Headers, FormData, Error, or binary buffer instances, so every parse receives the same mutable instance and mutating one result corrupts later parses. Pass a factory returning a fresh instance (for example () => new Date(epoch) for a fixed timestamp, or allocating a fresh buffer or object on each call).",
    },
  },
  createOnce(context) {
    return {
      before() {
        const text = context.sourceCode.text;
        if (
          !text.includes("zod") ||
          (!text.includes("catch") && !text.includes("default")) ||
          isGeneratedFile({ filename: context.filename, cwd: context.cwd }, text) ||
          !context.sourceCode.ast.body.some(
            (statement) => statement.type === "ImportDeclaration" && statement.importKind !== "type" && isZod4Module(statement.source.value),
          ) ||
          hasDynamicCodeExecution(context.sourceCode) ||
          !namespaceStable(context.sourceCode)
        ) {
          return false;
        }
        return undefined;
      },
      CallExpression(node: ESTree.CallExpression) {
        const diagnostic = diagnoseFallbackCall(node, context.sourceCode);
        if (diagnostic !== null) context.report(diagnostic);
      },
    };
  },
});
