/**
 * @fileoverview no-unproven-zod-custom — `z.custom<T>(check)` must not claim plain data that `check` does not prove.
 *
 * Zod only runs the callback and returns the raw value as `T`, so an unproven
 * `T` is a type assertion. Typed: the walk collects the calls and
 * `Program:exit` asks tsrs what each check proves (the type of a predicate, or
 * the input type of a schema whose `safeParse(value).success` is returned) and
 * whether that is assignable to `T`. Everything that `z.object` cannot
 * describe, such as functions and class instances, is left alone.
 */

import type { IndexKind, ObjectType, Symbol as TsSymbol, Type, TypeReference } from "tsrs/sync";

import { defineRule, type ESTree, type Node, type SourceCode } from "../types.js";
import { unwrapChain, unwrapExpression } from "../utils/ast.js";
import { type NativeTypes, nativeTypes, unionMembers } from "../utils/checked-native-source.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { stableConstInitializer, stableFunctionDeclaration } from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName, staticString } from "../utils/static-string.js";
import { type TsrsServices, tsrsServices } from "../utils/tsrs-services.js";
import { zodFactory } from "./_zod-schema.js";
import { cachedIsAssignable, ensureZodContracts, type ZodParseCandidate, zodParseCandidate, type ZodTypeCache, zodTypeCache } from "./_zod-tsrs-cache.js";
import { inlineCustom, primitiveLiteral } from "./no-invalid-zod-custom-parse.js";

const NAME = "no-unproven-zod-custom";
const MAX_TYPES = 2000;
/** A longer chain of types is left alone: a generic type that keeps growing could overflow the stack before it meets `MAX_TYPES`. */
const MAX_DEPTH = 200;
const MAX_NAMED_FIELDS = 2;
const MAX_HELPERS = 3;
const MAX_OR_BRANCHES = 8;
const MAX_CARTESIAN_BRANCHES = 32;
const PRIMITIVE_TYPEOF: ReadonlySet<string> = new Set(["string", "number", "boolean", "bigint", "symbol"]);
const CATCH_TRANSPARENT_METHODS: ReadonlySet<string> = new Set(["brand", "default", "describe", "meta", "nullable", "nullish", "optional", "readonly"]);
const ZOD_INNER_DEF_TYPES: ReadonlySet<string> = new Set(["default", "lazy", "nonoptional", "nullable", "optional", "prefault", "readonly"]);
const ZOD_NON_IDENTITY_DEF_TYPES: ReadonlySet<string> = new Set(["catch", "default", "function", "object", "pipe", "prefault", "transform"]);
const FUNCTION_PROTOTYPE_KEYS: ReadonlySet<string> = new Set(["apply", "arguments", "bind", "call", "caller", "length", "name", "prototype", "toString"]);
const BUILTIN_GLOBAL_FUNCTIONS: ReadonlySet<string> = new Set(["Array", "BigInt", "Boolean", "Number", "Object", "String", "Symbol", "isFinite", "isNaN", "parseFloat", "parseInt"]);
const BUILTIN_GLOBAL_OBJECTS: ReadonlySet<string> = new Set(["Array", "Date", "Error", "Function", "JSON", "Map", "Math", "Number", "Object", "Promise", "Reflect", "RegExp", "Set", "String", "Symbol"]);

type Parameter = Node & { readonly name: string };
type FunctionNode = ESTree.ArrowFunctionExpression | ESTree.Function;
type Variable = NonNullable<ReturnType<typeof findVariable>>;

interface GuardPrereq {
  readonly guards: readonly Node[];
  readonly schemas: readonly Node[];
  readonly instanceofTypes: readonly Node[];
  readonly parseSchema?: Node;
}

type TargetRef =
  | { readonly kind: "param"; readonly parseSchema?: Node }
  | { readonly kind: "prop"; readonly name: string; readonly prereq: GuardPrereq | undefined };

interface PropertyCheck {
  readonly property: string;
  readonly guard?: Node;
  readonly schema?: Node;
  readonly instanceofCtor?: Node;
  readonly allowsNull?: boolean;
  readonly allowsUndefined?: boolean;
  readonly prereq: GuardPrereq | undefined;
}

interface GuardedMethodFact {
  readonly name: string;
  readonly prereq: GuardPrereq | undefined;
}

interface GuardedPrimitiveFact {
  readonly name: string;
  readonly kind: string;
  readonly prereq: GuardPrereq | undefined;
}

interface GuardedExprFact {
  readonly name: string;
  readonly expr: Node;
  readonly prereq: GuardPrereq | undefined;
}

interface GuardedExprSetFact {
  readonly name: string;
  readonly exprs: readonly Node[];
  readonly prereq: GuardPrereq | undefined;
}

interface InlineProof {
  readonly callable: boolean;
  readonly isObject: boolean;
  readonly isNonNull: boolean;
  readonly paramPrimitive: string | undefined;
  readonly paramLiteralNodes: readonly Node[];
  readonly instanceofTypes: readonly Node[];
  readonly methods: readonly GuardedMethodFact[];
  readonly primitives: readonly GuardedPrimitiveFact[];
  readonly literalExprs: readonly GuardedExprFact[];
  readonly literalExprSets: readonly GuardedExprSetFact[];
  readonly propertyChecks: readonly PropertyCheck[];
}

interface MutableInlineProof {
  callable: boolean;
  isObject: boolean;
  isNonNull: boolean;
  paramPrimitive: string | undefined;
  readonly paramLiteralNodes: Node[];
  readonly instanceofTypes: Node[];
  readonly methods: GuardedMethodFact[];
  readonly primitives: GuardedPrimitiveFact[];
  readonly literalExprs: GuardedExprFact[];
  readonly literalExprSets: GuardedExprSetFact[];
  readonly propertyChecks: PropertyCheck[];
}

interface Check {
  /** Functions that return whether the value passes: their type predicates count. */
  readonly guards: readonly Node[];
  /** Schemas whose `safeParse(value).success` the check requires. */
  readonly schemas: readonly Node[];
  /** `null` passes too. */
  readonly allowsNull: boolean;
  readonly allowsUndefined: boolean;
  readonly inline: InlineProof;
  readonly branches?: readonly Check[];
}

const EMPTY_INLINE: InlineProof = {
  callable: false,
  isObject: false,
  isNonNull: false,
  paramPrimitive: undefined,
  paramLiteralNodes: [],
  instanceofTypes: [],
  methods: [],
  primitives: [],
  literalExprs: [],
  literalExprSets: [],
  propertyChecks: [],
};

/** No check, or one that returns a constant. */
const UNCHECKED: Check = { guards: [], schemas: [], allowsNull: false, allowsUndefined: false, inline: EMPTY_INLINE };

interface Shape {
  /** Some leaf says more than `unknown`, `null` or `undefined`. */
  claims: boolean;
  /** A brand or template literal, which a sound check may prove without TypeScript seeing it. */
  refined: boolean;
}

/** One comparison of two types: the pairs it has met, and how deep it is. */
interface Walk {
  readonly pairs: Map<string, boolean>;
  readonly depth: number;
}

interface Proof {
  readonly type: Type;
  readonly caughtFields: ReadonlySet<string> | undefined;
  readonly annotatedFields: ReadonlyMap<string, Type> | undefined;
}

interface Finding {
  readonly messageId: "unproven" | "unprovenParameter" | "unprovenCallable" | "unprovenCallableProperties" | "unprovenBinding" | "unprovenBindingFields" | "unprovenUnion";
  readonly fields: string;
}

interface BindingSpec {
  readonly methods: readonly TsSymbol[];
  readonly nullableMethods: readonly TsSymbol[];
  readonly dataFields: readonly TsSymbol[];
  readonly optionalDataFields: readonly TsSymbol[];
}

interface MissingBindingParts {
  readonly methods: readonly TsSymbol[];
  readonly dataFields: readonly TsSymbol[];
}

interface Env {
  readonly native: NativeTypes;
  readonly cache: ZodTypeCache;
  readonly source: SourceCode;
}

interface NullishFlags {
  readonly allowsNull: boolean;
  readonly allowsUndefined: boolean;
}

interface StrippedDisjuncts extends NullishFlags {
  readonly branches: readonly Node[];
}

interface FactContext {
  readonly parameter: Parameter;
  readonly source: SourceCode;
  readonly depth: number;
  readonly aliases: Map<Variable, TargetRef>;
  readonly parseVars: Map<Variable, Node>;
  readonly guards: Node[];
  readonly schemas: Node[];
  readonly inline: MutableInlineProof;
  allowsNull: boolean;
  allowsUndefined: boolean;
  readonly seen: Set<Node>;
  readonly orGroups: (readonly Node[])[];
  readonly helperBranches: (readonly Check[])[];
}

export default defineRule({
  meta: {
    type: "problem",
    docs: {
      description: "Do not give z.custom a plain data, callable, or method-bearing type that its check does not prove.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      unproven:
        "TypeScript cannot see a check in `z.custom<{{type}}>` that proves `{{type}}`{{fields}}, yet every value that passes gets that type. Describe the data with `z.object`, or `z.looseObject` to keep unknown keys (or `z.enum`, `z.array`, `z.discriminatedUnion`), and take the type from `z.infer`.",
      unprovenParameter:
        "The caller picks `{{type}}`, and TypeScript cannot see a check in `z.custom<{{type}}>` that proves it. Take the caller's schema as a parameter (`schema: z.ZodType<{{type}}>`) and use that.",
      unprovenCallable:
        "TypeScript cannot see a check in `z.custom<{{type}}>` that proves the value is a function. Keep `z.custom` and check a module-level `z.function()` schema with `FnSchema.safeParse(value).success`.",
      unprovenCallableProperties:
        'TypeScript cannot see a check in `z.custom<{{type}}>` that verifies both that the value is a function and its required properties{{fields}}. Keep `z.custom`, verify the value with a module-level `z.instanceof(Function)` schema (or `typeof value === "function"`), and validate each required method or property on the function.',
      unprovenBinding:
        "TypeScript cannot see a check in `z.custom<{{type}}>` that verifies its required methods{{fields}}. Keep `z.custom` to preserve `this` binding, and check a module-level `z.looseObject({ ...: z.function() })` schema with `.safeParse(value).success`.",
      unprovenBindingFields:
        "TypeScript cannot see a check in `z.custom<{{type}}>` that verifies its required fields{{fields}}. Keep `z.custom` to preserve `this` binding, and validate those fields in the module-level `z.looseObject({ ... })` schema passed to `.safeParse(value).success`.",
      unprovenUnion:
        "TypeScript cannot see a check in `z.custom<{{type}}>` that verifies every variant of `{{type}}`. Keep `z.custom` and validate each variant with a module-level schema (such as a `z.union` or disjunctive `.safeParse(value).success` checks).",
    },
  },
  createOnce(context) {
    let tsrs: TsrsServices | null = null;
    let calls: ESTree.CallExpression[] = [];
    let literalParses = new Set<Node>();

    return {
      before() {
        tsrs = null;
        calls = [];
        literalParses = new Set();
        const text = context.sourceCode.text;
        if (!text.includes("custom") || !text.includes("zod") || isGeneratedFile({ filename: context.filename, cwd: context.cwd }, text)) return false;
        tsrs = tsrsServices(context);
        return tsrs !== null;
      },
      CallExpression(node) {
        // `no-invalid-zod-custom-parse` compares this literal with the primitive type, so the claim is already decided.
        const custom = inlineCustom(node);
        const [value] = node.arguments;
        if (custom !== undefined && value !== undefined && primitiveLiteral(value) !== undefined) literalParses.add(custom);
        if (zodFactory(node.callee, context.sourceCode) === "custom") calls.push(node);
      },
      "Program:exit"() {
        if (calls.length === 0 || tsrs === null) return;
        const findings = tsrs.run((file) => {
          const env: Env = { native: nativeTypes(file), cache: zodTypeCache(file), source: context.sourceCode };
          return calls.map((node) => inspect(env, node, literalParses.has(node)));
        });
        findings?.forEach((finding, i) => {
          const node = calls[i];
          if (finding === undefined || node === undefined) return;
          // A fake that stands in for a generic client has no schema to take.
          if (finding.messageId === "unprovenParameter" && isTestFile({ filename: context.filename, cwd: context.cwd })) return;
          context.report({ node, messageId: finding.messageId, data: { type: typeText(node, context.sourceCode), fields: finding.fields } });
        });
      },
    };
  },
});

function inspect(env: Env, node: ESTree.CallExpression, literalParse: boolean): Finding | undefined {
  const { checker, sync, ...native } = env.native;
  const [argument] = node.arguments;
  const [typeNode] = node.typeArguments?.params ?? [];
  const location = typeNode && native.outerNode(typeNode);
  if (location === undefined || argument?.type === "SpreadElement") return undefined;
  const target = checker.getTypeAtLocation(location);
  const check = argument === undefined ? UNCHECKED : checkOf(argument, env.source);
  const proofs = proofsOf(env, check);
  if (proofs === undefined || isCheckProven(env, target, check, proofs)) return undefined;
  const messageId = (target.flags & sync.TypeFlags.TypeParameter) === 0 ? "unproven" : "unprovenParameter";
  const domain = messageId === "unproven" ? target : checker.getBaseConstraintOfType(target);
  if (domain === undefined) return { messageId, fields: "" };
  const leaves = unionMembers(domain).map((member) => leafKind(env.native, member));
  if (leaves.every((leaf) => leaf !== undefined)) {
    // A test such as a regular expression is the documented use for one primitive, so only a missing check or a known proof can fall short.
    const short = check === UNCHECKED ? !literalParse : proofs.length > 0 && !leaves.includes("refined");
    return short && !unionMembers(domain).some((member) => member.isIntersectionType()) ? { messageId, fields: "" } : undefined;
  }
  const shape = plainShape(env.native, domain);
  if (messageId === "unprovenParameter") return shape && { messageId, fields: "" };
  if (shape?.claims === true) return dataGap(env, target, proofs, { refined: shape.refined, words: wordsOf(argument, env.source) });
  if (callableTarget(env.native, target)) return callableGap(env, target, check, proofs);
  return bindingGap(env, target, argument, check, proofs) ?? mixedUnionGap(env, target, check, proofs);
}

function isCheckProven(env: Env, target: Type, check: Check, proofs: readonly Proof[]): boolean {
  if (!nullabilityOk(env.native, target, check)) return false;
  if (proofs.some((proof) => provesProof(env, proof, target))) return true;
  if (check.branches === undefined || check.branches.length === 0) return false;
  return check.branches.every((branch) => {
    const branchProofs = proofsOf(env, branch);
    return branchProofs !== undefined && isCheckProven(env, target, branch, branchProofs);
  });
}

function nullabilityOk({ sync }: NativeTypes, target: Type, { allowsNull, allowsUndefined }: NullishFlags): boolean {
  const members = unionMembers(target);
  const missingNull = allowsNull && !members.some((member) => (member.flags & sync.TypeFlags.Null) !== 0);
  const missingUndefined = allowsUndefined && !members.some((member) => (member.flags & sync.TypeFlags.Undefined) !== 0);
  return !missingNull && !missingUndefined;
}

function checkOf(argument: Node, source: SourceCode, depth = 0): Check {
  const callback = unwrapExpression(argument);
  const owner = depth > MAX_HELPERS ? undefined : functionOf(callback, source);
  const guards: Node[] = [callback];
  if (owner === undefined) return { guards, schemas: [], allowsNull: false, allowsUndefined: false, inline: EMPTY_INLINE };
  if (isConstantReturn(owner)) return UNCHECKED;
  const parameter = owner.params[0];
  if (parameter?.type !== "Identifier") return { guards, schemas: [], allowsNull: false, allowsUndefined: false, inline: EMPTY_INLINE };
  const ctx = createFactContext(parameter, source, depth, guards);
  if (owner.body?.type === "BlockStatement") return checkBlock(owner.body, callback, ctx);
  if (owner.body === null) return { guards, schemas: [], allowsNull: false, allowsUndefined: false, inline: EMPTY_INLINE };
  return finishReturnExpr(unwrapExpression(owner.body), ctx);
}

function createFactContext(parameter: Parameter, source: SourceCode, depth: number, guards: Node[]): FactContext {
  return {
    parameter,
    source,
    depth,
    aliases: new Map(),
    parseVars: new Map(),
    guards,
    schemas: [],
    inline: {
      callable: false,
      isObject: false,
      isNonNull: false,
      paramPrimitive: undefined,
      paramLiteralNodes: [],
      instanceofTypes: [],
      methods: [],
      primitives: [],
      literalExprs: [],
      literalExprSets: [],
      propertyChecks: [],
    },
    allowsNull: false,
    allowsUndefined: false,
    seen: new Set(),
    orGroups: [],
    helperBranches: [],
  };
}

function cloneFactContext(base: FactContext): FactContext {
  return {
    parameter: base.parameter,
    source: base.source,
    depth: base.depth,
    aliases: new Map(base.aliases),
    parseVars: new Map(base.parseVars),
    guards: [...base.guards],
    schemas: [...base.schemas],
    inline: {
      callable: base.inline.callable,
      isObject: base.inline.isObject,
      isNonNull: base.inline.isNonNull,
      paramPrimitive: base.inline.paramPrimitive,
      paramLiteralNodes: [...base.inline.paramLiteralNodes],
      instanceofTypes: [...base.inline.instanceofTypes],
      methods: [...base.inline.methods],
      primitives: [...base.inline.primitives],
      literalExprs: [...base.inline.literalExprs],
      literalExprSets: [...base.inline.literalExprSets],
      propertyChecks: [...base.inline.propertyChecks],
    },
    allowsNull: base.allowsNull,
    allowsUndefined: base.allowsUndefined,
    seen: new Set(base.seen),
    orGroups: [],
    helperBranches: [...base.helperBranches],
  };
}

function isConstantReturn({ body }: FunctionNode): boolean {
  if (body === null) return false;
  if (body.type !== "BlockStatement") return unwrapExpression(body).type === "Literal";
  const first = body.body.find((statement) => statement.type !== "VariableDeclaration");
  return first?.type === "ReturnStatement" && first.argument !== null && unwrapExpression(first.argument).type === "Literal";
}

/** The only result of a function that does nothing but name constants or early guards first. */
function checkBlock(block: ESTree.BlockStatement, callback: Node, ctx: FactContext): Check {
  const fallback: Check = { guards: [callback], schemas: [], allowsNull: false, allowsUndefined: false, inline: EMPTY_INLINE };
  let hasEarlyGuard = false;
  for (let i = 0; i < block.body.length; i += 1) {
    const statement = block.body[i];
    if (statement === undefined) continue;
    if (statement.type === "VariableDeclaration") {
      recordLocalAliases(statement, ctx);
      continue;
    }
    if (statement.type === "IfStatement") {
      const rest = block.body.slice(i + 1);
      const terminal = trySequentialTrueChain(statement, rest, ctx) ?? tryTerminalIf(statement, rest, callback, ctx);
      if (terminal !== undefined) return terminal;
      const guard = applyEarlyGuard(statement, ctx);
      if (guard === "abort") return fallback;
      hasEarlyGuard ||= guard === "guard";
      continue;
    }
    if (statement.type === "ReturnStatement") return finishBlockReturn(statement, hasEarlyGuard, ctx);
    return fallback;
  }
  return fallback;
}

function trySequentialTrueChain(
  first: ESTree.IfStatement,
  rest: readonly ESTree.Statement[],
  ctx: FactContext,
): Check | undefined {
  const tests: Node[] = [];
  let terminated = false;
  let current: ESTree.Statement | undefined = first;
  let index = 0;
  while (current !== undefined) {
    if (current.type === "IfStatement" && returnedBoolean(current.consequent) === true) {
      tests.push(current.test);
      if (current.alternate !== null) {
        if (returnedBoolean(current.alternate) === false && index === rest.length) {
          terminated = true;
          break;
        }
        current = current.alternate;
        continue;
      }
      current = rest[index];
      index += 1;
      continue;
    }
    if (index === rest.length) terminated = collectChainTail(current, tests);
    break;
  }
  if (!terminated || tests.length < 2 || tests.length > MAX_OR_BRANCHES) return undefined;
  return expandDisjunctiveTests(tests, ctx);
}

function collectChainTail(statement: ESTree.Statement, tests: Node[]): boolean {
  if (returnedBoolean(statement) === false) return true;
  if (statement.type !== "ReturnStatement" || statement.argument === null) return false;
  const tail = unwrapExpression(statement.argument);
  if (tail.type === "Literal") return false;
  tests.push(...flattenOr(tail));
  return true;
}

function expandDisjunctiveTests(tests: readonly Node[], ctx: FactContext): Check {
  const expanded: Check[] = [];
  for (const test of tests) {
    const nullish = nullishCheckKind(test, ctx);
    if (nullish !== undefined) {
      ctx.allowsNull ||= nullish.allowsNull;
      ctx.allowsUndefined ||= nullish.allowsUndefined;
      continue;
    }
    const branchCtx = cloneFactContext(ctx);
    collectFact(test, false, branchCtx);
    expanded.push(...expandLeafChecks(buildCheck(branchCtx)));
  }
  return combineBranchChecks(ctx, expanded);
}

function tryTerminalIf(
  statement: ESTree.IfStatement,
  rest: readonly ESTree.Statement[],
  callback: Node,
  ctx: FactContext,
): Check | undefined {
  const [only, extra] = rest;
  const falseAfter = statement.alternate !== null
    ? returnedBoolean(statement.alternate) === false
    : only !== undefined && extra === undefined && returnedBoolean(only) === false;
  if (falseAfter) return resolveFalseAfterIf(statement, callback, ctx);
  if (statement.alternate !== null && rest.length === 0) return resolveIfElse(statement, callback, ctx);
  return undefined;
}

function resolveFalseAfterIf(statement: ESTree.IfStatement, callback: Node, ctx: FactContext): Check | undefined {
  const consBool = returnedBoolean(statement.consequent);
  if (consBool === false) return UNCHECKED;
  if (consBool === true) return finishReturnExpr(statement.test, ctx);
  collectFact(statement.test, false, ctx);
  return resolveBranchStatement(statement.consequent, callback, ctx, true);
}

function resolveIfElse(statement: ESTree.IfStatement, callback: Node, ctx: FactContext): Check | undefined {
  if (statement.alternate === null) return undefined;
  const consBool = returnedBoolean(statement.consequent);
  if (consBool === false) {
    collectFact(statement.test, true, ctx);
    return resolveBranchStatement(statement.alternate, callback, ctx, true);
  }
  if (consBool === true) {
    const nullish = nullishCheckKind(statement.test, ctx);
    if (nullish !== undefined) {
      ctx.allowsNull ||= nullish.allowsNull;
      ctx.allowsUndefined ||= nullish.allowsUndefined;
      return resolveBranchStatement(statement.alternate, callback, ctx, false);
    }
  }
  const leftCtx = cloneFactContext(ctx);
  const rightCtx = cloneFactContext(ctx);
  collectFact(statement.test, false, leftCtx);
  collectFact(statement.test, true, rightCtx);
  const left = consBool === true ? buildCheck(leftCtx) : resolveBranchStatement(statement.consequent, callback, leftCtx, true);
  const right = resolveBranchStatement(statement.alternate, callback, rightCtx, true);
  if (left === undefined || right === undefined) return undefined;
  return combineBranchChecks(ctx, [...expandLeafChecks(left), ...expandLeafChecks(right)]);
}

function resolveBranchStatement(
  statement: ESTree.Statement,
  callback: Node,
  ctx: FactContext,
  hasEarlyGuard: boolean,
): Check | undefined {
  if (statement.type === "BlockStatement") return checkBlock(statement, callback, ctx);
  if (statement.type === "ReturnStatement") return finishBlockReturn(statement, hasEarlyGuard, ctx);
  if (statement.type === "IfStatement") return tryTerminalIf(statement, [], callback, ctx);
  return undefined;
}

function applyEarlyGuard(statement: ESTree.IfStatement, ctx: FactContext): "guard" | "nullable" | "abort" {
  if (statement.alternate !== null) return "abort";
  const outcome = returnedBoolean(statement.consequent);
  if (outcome === false) {
    collectFact(statement.test, true, ctx);
    return "guard";
  }
  if (outcome === true) {
    const nullish = nullishCheckKind(statement.test, ctx);
    if (nullish !== undefined) {
      ctx.allowsNull ||= nullish.allowsNull;
      ctx.allowsUndefined ||= nullish.allowsUndefined;
      return "nullable";
    }
  }
  return "abort";
}

function finishBlockReturn(statement: ESTree.ReturnStatement, hasEarlyGuard: boolean, ctx: FactContext): Check {
  if (statement.argument === null) return UNCHECKED;
  const result = unwrapExpression(statement.argument);
  if (result.type === "Literal") {
    return result.value === true && hasEarlyGuard ? buildCheck(ctx) : UNCHECKED;
  }
  return finishReturnExpr(result, ctx);
}

function finishReturnExpr(result: Node, ctx: FactContext): Check {
  const stripped = stripNullishDisjuncts(result, ctx);
  ctx.allowsNull ||= stripped.allowsNull;
  ctx.allowsUndefined ||= stripped.allowsUndefined;
  if (stripped.branches.length === 0) return buildCheck(ctx);
  const [single, second] = stripped.branches;
  if (single !== undefined && second === undefined) {
    collectFact(single, false, ctx);
    return buildCheck(ctx);
  }
  if (stripped.branches.length > MAX_OR_BRANCHES) return buildCheck(ctx);
  const expanded: Check[] = [];
  for (const branchNode of stripped.branches) {
    const branchCtx = cloneFactContext(ctx);
    collectFact(branchNode, false, branchCtx);
    expanded.push(...expandLeafChecks(buildCheck(branchCtx)));
  }
  return combineBranchChecks(ctx, expanded);
}

function buildCheck(ctx: FactContext): Check {
  const base: Check = {
    guards: ctx.guards,
    schemas: ctx.schemas,
    allowsNull: ctx.allowsNull,
    allowsUndefined: ctx.allowsUndefined,
    inline: ctx.inline,
  };
  let branches: Check[] = [base];
  if (ctx.orGroups.length > 0) {
    const expanded = expandOrGroups(ctx);
    if (expanded !== undefined) branches = expanded;
  }
  if (ctx.helperBranches.length > 0) {
    branches = expandHelperBranches(branches, ctx.helperBranches);
  }
  return branches.length > 1 ? { ...base, branches } : (branches[0] ?? base);
}

function expandOrGroups(ctx: FactContext): Check[] | undefined {
  let combos: Node[][] = [[]];
  for (const group of ctx.orGroups) {
    if (combos.length * group.length > MAX_CARTESIAN_BRANCHES) return undefined;
    combos = combos.flatMap((prev) => group.map((item) => [...prev, item]));
  }
  if (combos.length <= 1) return undefined;
  const results: Check[] = [];
  for (const combo of combos) {
    const branchCtx = cloneFactContext(ctx);
    for (const expr of combo) collectFact(expr, false, branchCtx);
    const built = buildCheck(branchCtx);
    results.push(...expandLeafChecks(built));
    if (results.length > MAX_CARTESIAN_BRANCHES) return undefined;
  }
  return results;
}

function expandHelperBranches(baseBranches: readonly Check[], helperGroups: readonly (readonly Check[])[]): Check[] {
  let current = [...baseBranches];
  for (const group of helperGroups) {
    if (group.length === 0 || current.length * group.length > MAX_CARTESIAN_BRANCHES) continue;
    current = current.flatMap((left) => group.map((right) => mergeTwoChecks(left, right)));
  }
  return current;
}

function mergeTwoChecks(left: Check, right: Check): Check {
  return {
    guards: [...left.guards, ...right.guards],
    schemas: [...left.schemas, ...right.schemas],
    allowsNull: left.allowsNull || right.allowsNull,
    allowsUndefined: left.allowsUndefined || right.allowsUndefined,
    inline: {
      callable: left.inline.callable || right.inline.callable,
      isObject: left.inline.isObject || right.inline.isObject,
      isNonNull: left.inline.isNonNull || right.inline.isNonNull,
      paramPrimitive: left.inline.paramPrimitive ?? right.inline.paramPrimitive,
      paramLiteralNodes: [...left.inline.paramLiteralNodes, ...right.inline.paramLiteralNodes],
      instanceofTypes: [...left.inline.instanceofTypes, ...right.inline.instanceofTypes],
      methods: [...left.inline.methods, ...right.inline.methods],
      primitives: [...left.inline.primitives, ...right.inline.primitives],
      literalExprs: [...left.inline.literalExprs, ...right.inline.literalExprs],
      literalExprSets: [...left.inline.literalExprSets, ...right.inline.literalExprSets],
      propertyChecks: [...left.inline.propertyChecks, ...right.inline.propertyChecks],
    },
  };
}

function expandLeafChecks(check: Check): readonly Check[] {
  return check.branches !== undefined && check.branches.length > 0 ? check.branches : [check];
}

function combineBranchChecks(ctx: FactContext, branches: readonly Check[]): Check {
  const base: Check = {
    guards: ctx.guards,
    schemas: ctx.schemas,
    allowsNull: ctx.allowsNull,
    allowsUndefined: ctx.allowsUndefined,
    inline: ctx.inline,
  };
  const [only, extra] = branches;
  if (only !== undefined && extra === undefined) {
    return { ...only, allowsNull: only.allowsNull || ctx.allowsNull, allowsUndefined: only.allowsUndefined || ctx.allowsUndefined };
  }
  return branches.length > 1 && branches.length <= MAX_CARTESIAN_BRANCHES ? { ...base, branches } : base;
}

function returnedBoolean(node: ESTree.Statement): boolean | undefined {
  if (node.type === "ReturnStatement") {
    const arg = node.argument === null ? undefined : unwrapExpression(node.argument);
    return arg?.type === "Literal" && typeof arg.value === "boolean" ? arg.value : undefined;
  }
  if (node.type !== "BlockStatement") return undefined;
  const last = node.body.at(-1);
  if (last?.type !== "ReturnStatement") return undefined;
  const outcome = returnedBoolean(last);
  if (outcome === undefined) return undefined;
  if (outcome === true) return node.body.length === 1 ? true : undefined;
  return node.body.slice(0, -1).every((item) =>
    item.type === "ExpressionStatement" || item.type === "VariableDeclaration" || item.type === "EmptyStatement",
  ) ? false : undefined;
}

function recordLocalAliases(declaration: ESTree.VariableDeclaration, ctx: FactContext): void {
  if (declaration.kind !== "const") return;
  const prereq = currentGuardPrereq(ctx);
  for (const declarator of declaration.declarations) {
    if (declarator.init === null || recordParseVarAlias(declarator, ctx)) continue;
    const initTarget = resolveTarget(declarator.init, ctx);
    if (initTarget === undefined) continue;
    const optionalChain = unwrapExpression(declarator.init).type === "ChainExpression";
    bindPatternAliases(declarator.id, initTarget, optionalChain ? "safe" : prereq, ctx);
  }
}

function recordParseVarAlias(declarator: ESTree.VariableDeclarator, ctx: FactContext): boolean {
  if (declarator.id.type !== "Identifier" || declarator.init === null) return false;
  const init = unwrapExpression(declarator.init);
  if (init.type !== "CallExpression") return false;
  const candidate = zodParseCandidate(init, ctx.source);
  if (candidate === null || !isParamTarget(resolveTarget(candidate.argument, ctx))) return false;
  const variable = findVariable(ctx.source.getScope(declarator.id), declarator.id.name);
  if (variable !== null) ctx.parseVars.set(variable, candidate.schema);
  return true;
}

function currentGuardPrereq(ctx: FactContext): "safe" | GuardPrereq | undefined {
  if (ctx.inline.isObject && ctx.inline.isNonNull) return "safe";
  const helperGuards = ctx.guards.slice(1);
  if (helperGuards.length === 0 && ctx.schemas.length === 0 && ctx.inline.instanceofTypes.length === 0) return undefined;
  return { guards: helperGuards, schemas: [...ctx.schemas], instanceofTypes: [...ctx.inline.instanceofTypes] };
}

function bindPatternAliases(pattern: Node, initTarget: TargetRef, prereq: "safe" | GuardPrereq | undefined, ctx: FactContext): void {
  const guardPrereq = prereq === "safe" ? undefined : prereq;
  if (pattern.type === "Identifier") {
    if (initTarget.kind === "prop" && prereq === undefined) return;
    const variable = findVariable(ctx.source.getScope(pattern), pattern.name);
    if (variable === null) return;
    ctx.aliases.set(variable, initTarget.kind === "prop"
      ? { kind: "prop", name: initTarget.name, prereq: initTarget.prereq ?? guardPrereq }
      : initTarget);
    return;
  }
  if (pattern.type !== "ObjectPattern" || initTarget.kind !== "param" || prereq === undefined) return;
  for (const prop of pattern.properties) {
    if (prop.type !== "Property" || prop.value.type !== "Identifier") continue;
    const name = objectPatternKey(prop, ctx.source);
    const variable = name === null ? null : findVariable(ctx.source.getScope(prop.value), prop.value.name);
    if (name !== null && variable !== null) ctx.aliases.set(variable, { kind: "prop", name, prereq: guardPrereq });
  }
}

function objectPatternKey(prop: { readonly computed: boolean; readonly key: Node }, source: SourceCode): string | null {
  if (prop.computed) return staticKeyString(prop.key, source);
  return prop.key.type === "Identifier" ? prop.key.name : staticString(prop.key);
}

function collectFact(raw: Node, negated: boolean, ctx: FactContext): void {
  const node = unwrapExpression(raw);
  if (ctx.seen.has(node)) return;
  ctx.seen.add(node);
  if (node.type === "UnaryExpression" && node.operator === "!") {
    collectFact(node.argument, !negated, ctx);
    return;
  }
  if (node.type === "LogicalExpression") {
    collectLogicalFact(node, negated, ctx);
    return;
  }
  if (node.type === "ConditionalExpression" && !negated) {
    collectConditionalFact(node, ctx);
    return;
  }
  if (node.type === "BinaryExpression") {
    collectBinaryFact(node.left, node.right, node.operator, negated, ctx);
    return;
  }
  if (node.type === "Identifier") {
    collectIdentifierFact(node, negated, ctx);
    return;
  }
  if (negated) return;
  if (node.type === "CallExpression") collectCallFact(node, ctx);
  collectParseFact(node, ctx);
}

function collectLogicalFact(node: ESTree.LogicalExpression, negated: boolean, ctx: FactContext): void {
  if ((!negated && node.operator === "&&") || (negated && node.operator === "||")) {
    collectFact(node.left, negated, ctx);
    collectFact(node.right, negated, ctx);
    return;
  }
  if (negated && node.operator === "&&") {
    if (isObjectOrFunctionDisjunction(node, true, ctx)) ctx.inline.isObject = true;
    return;
  }
  if (node.operator !== "||") return;
  if (isObjectOrFunctionDisjunction(node, false, ctx)) {
    ctx.inline.isObject = true;
    return;
  }
  if (isNonNullObjectOrFunctionDisjunction(node, ctx)) {
    ctx.inline.isObject = true;
    ctx.inline.isNonNull = true;
    return;
  }
  const parts = flattenOr(node);
  const propSet = extractSinglePropEqualityGroup(parts, ctx);
  if (propSet !== undefined) {
    ctx.inline.literalExprSets.push(propSet);
    return;
  }
  if (parts.length > 1 && parts.length <= MAX_OR_BRANCHES) ctx.orGroups.push(parts);
}

function extractSinglePropEqualityGroup(parts: readonly Node[], ctx: FactContext): GuardedExprSetFact | undefined {
  if (parts.length < 2) return undefined;
  let sharedName: string | undefined;
  let sharedPrereq: GuardPrereq | undefined;
  const exprs: Node[] = [];
  for (const rawPart of parts) {
    const part = unwrapExpression(rawPart);
    if (part.type !== "BinaryExpression" || part.operator !== "===") return undefined;
    const eq = extractPropEqualityPair(part.left, part.right, ctx);
    if (eq === undefined || (sharedName !== undefined && eq.name !== sharedName)) return undefined;
    sharedName = eq.name;
    sharedPrereq ??= eq.prereq;
    exprs.push(eq.expr);
  }
  return sharedName === undefined ? undefined : { name: sharedName, exprs, prereq: sharedPrereq };
}

function extractPropEqualityPair(left: Node, right: Node, ctx: FactContext): GuardedExprFact | undefined {
  const leftTarget = resolveTarget(left, ctx);
  if (leftTarget?.kind === "prop") return { name: leftTarget.name, expr: right, prereq: leftTarget.prereq };
  const rightTarget = resolveTarget(right, ctx);
  return rightTarget?.kind === "prop" ? { name: rightTarget.name, expr: left, prereq: rightTarget.prereq } : undefined;
}

function isObjectOrFunctionDisjunction(node: ESTree.LogicalExpression, negated: boolean, ctx: FactContext): boolean {
  const parts = negated ? flattenAnd(node) : flattenOr(node);
  return parts.length >= 2 && parts.every((part) => isParamTypeofCheck(part, negated, ctx));
}

function isNonNullObjectOrFunctionDisjunction(node: ESTree.LogicalExpression, ctx: FactContext): boolean {
  const parts = flattenOr(node);
  if (parts.length < 2) return false;
  return parts.every((part) => {
    const sub = createFactContext(ctx.parameter, ctx.source, ctx.depth, []);
    collectFact(part, false, sub);
    return sub.inline.callable || (sub.inline.isObject && sub.inline.isNonNull);
  });
}

function isParamTypeofCheck(raw: Node, negated: boolean, ctx: FactContext): boolean {
  const node = unwrapExpression(raw);
  if (node.type !== "BinaryExpression") return false;
  const op = effectiveEqualityOp(node.operator, negated);
  if (op !== "===" && op !== "==") return false;
  const lhs = unwrapExpression(node.left);
  const rhs = unwrapExpression(node.right);
  const typeofNode = lhs.type === "UnaryExpression" && lhs.operator === "typeof" ? lhs
    : rhs.type === "UnaryExpression" && rhs.operator === "typeof" ? rhs : undefined;
  if (typeofNode === undefined) return false;
  const kind = staticString(typeofNode === lhs ? rhs : lhs);
  return (kind === "object" || kind === "function") &&
    isParamTarget(resolveTarget(typeofNode.argument, ctx));
}

function collectConditionalFact(node: ESTree.ConditionalExpression, ctx: FactContext): void {
  const consequent = unwrapExpression(node.consequent);
  const alternate = unwrapExpression(node.alternate);
  if (alternate.type === "Literal" && alternate.value === false) {
    collectFact(node.test, false, ctx);
    if (!(consequent.type === "Literal" && consequent.value === true)) collectFact(consequent, false, ctx);
    return;
  }
  if (consequent.type === "Literal" && consequent.value === false) {
    collectFact(node.test, true, ctx);
    if (!(alternate.type === "Literal" && alternate.value === true)) collectFact(alternate, false, ctx);
    return;
  }
  if (consequent.type === "Literal" && consequent.value === true) {
    const nullish = nullishCheckKind(node.test, ctx);
    if (nullish !== undefined) {
      ctx.allowsNull ||= nullish.allowsNull;
      ctx.allowsUndefined ||= nullish.allowsUndefined;
      collectFact(alternate, false, ctx);
    }
  }
}

function collectIdentifierFact(node: Node, negated: boolean, ctx: FactContext): void {
  if (isParamTarget(resolveTarget(node, ctx))) {
    if (!negated) ctx.inline.isNonNull = true;
    return;
  }
  const init = constantValue(node, ctx.source);
  if (init !== undefined && init !== node) collectFact(init, negated, ctx);
}

function collectCallFact(call: ESTree.CallExpression, ctx: FactContext): void {
  const [tested] = call.arguments;
  if (tested === undefined || tested.type === "SpreadElement") return;
  const target = resolveTarget(tested, ctx);
  if (target?.kind === "param") {
    if (isGlobalIdentifier(call.callee, "Boolean", ctx.source)) ctx.inline.isNonNull = true;
    else mergeHelperCheck(checkOf(call.callee, ctx.source, ctx.depth + 1), ctx);
    return;
  }
  if (target?.kind !== "prop") return;
  const helper = ctx.depth < MAX_HELPERS ? checkOf(call.callee, ctx.source, ctx.depth + 1) : undefined;
  ctx.inline.propertyChecks.push({
    property: target.name,
    guard: call.callee,
    allowsNull: helper?.allowsNull ?? false,
    allowsUndefined: helper?.allowsUndefined ?? false,
    prereq: target.prereq,
  });
  if (helper?.inline.callable === true && !helper.allowsNull && !helper.allowsUndefined) {
    ctx.inline.methods.push({ name: target.name, prereq: target.prereq });
  }
}

function collectParseFact(node: Node, ctx: FactContext): void {
  const candidate = successfulParse(node, ctx.source);
  if (candidate === null) return;
  const target = resolveTarget(candidate.argument, ctx);
  if (target?.kind === "param") ctx.schemas.push(candidate.schema);
  else if (target?.kind === "prop") {
    ctx.inline.propertyChecks.push({ property: target.name, schema: candidate.schema, prereq: target.prereq });
  }
}

function mergeHelperCheck(helper: Check, ctx: FactContext): void {
  ctx.guards.push(...helper.guards);
  ctx.schemas.push(...helper.schemas);
  ctx.allowsNull ||= helper.allowsNull;
  ctx.allowsUndefined ||= helper.allowsUndefined;
  ctx.inline.callable ||= helper.inline.callable;
  ctx.inline.isObject ||= helper.inline.isObject;
  ctx.inline.isNonNull ||= helper.inline.isNonNull;
  ctx.inline.paramPrimitive ??= helper.inline.paramPrimitive;
  ctx.inline.paramLiteralNodes.push(...helper.inline.paramLiteralNodes);
  ctx.inline.instanceofTypes.push(...helper.inline.instanceofTypes);
  ctx.inline.methods.push(...helper.inline.methods);
  ctx.inline.primitives.push(...helper.inline.primitives);
  ctx.inline.literalExprs.push(...helper.inline.literalExprs);
  ctx.inline.literalExprSets.push(...helper.inline.literalExprSets);
  ctx.inline.propertyChecks.push(...helper.inline.propertyChecks);
  if (helper.branches !== undefined && helper.branches.length > 0) ctx.helperBranches.push(helper.branches);
}

function collectBinaryFact(left: Node, right: Node, operator: ESTree.BinaryOperator, negated: boolean, ctx: FactContext): void {
  if (!negated && operator === "instanceof") {
    collectInstanceofFact(left, right, ctx);
    return;
  }
  const op = effectiveEqualityOp(operator, negated);
  if (op === "===" || op === "==") collectEqualityFact(left, right, op, ctx);
  else if (op === "!==" || op === "!=") collectNonNullFact(left, right, op, ctx);
}

function collectInstanceofFact(left: Node, right: Node, ctx: FactContext): void {
  const target = resolveTarget(left, ctx);
  if (target === undefined) return;
  if (target.kind === "param") {
    ctx.inline.instanceofTypes.push(right);
    if (isGlobalIdentifier(right, "Object", ctx.source)) {
      ctx.inline.isObject = true;
      ctx.inline.isNonNull = true;
    }
    return;
  }
  ctx.inline.propertyChecks.push({ property: target.name, instanceofCtor: right, prereq: target.prereq });
}

function collectNonNullFact(left: Node, right: Node, op: "!==" | "!=", ctx: FactContext): void {
  const paramSide = isParamTarget(resolveTarget(left, ctx))
    ? right
    : isParamTarget(resolveTarget(right, ctx))
      ? left
      : undefined;
  if (paramSide === undefined) return;
  const other = unwrapExpression(paramSide);
  const isNullLiteral = other.type === "Literal" && other.value === null;
  const isUndefinedId = isGlobalIdentifier(other, "undefined", ctx.source);
  if (isNullLiteral || (op === "!=" && isUndefinedId)) ctx.inline.isNonNull = true;
}

function collectEqualityFact(left: Node, right: Node, op: "===" | "==", ctx: FactContext): void {
  if (collectTypeofEquality(left, right, ctx) || op !== "===") return;
  const leftTarget = resolveTarget(left, ctx);
  const rightTarget = resolveTarget(right, ctx);
  if (leftTarget?.kind === "prop") {
    ctx.inline.literalExprs.push({ name: leftTarget.name, expr: right, prereq: leftTarget.prereq });
    return;
  }
  if (rightTarget?.kind === "prop") {
    ctx.inline.literalExprs.push({ name: rightTarget.name, expr: left, prereq: rightTarget.prereq });
    return;
  }
  if (leftTarget?.kind === "param") ctx.inline.paramLiteralNodes.push(right);
  else if (rightTarget?.kind === "param") ctx.inline.paramLiteralNodes.push(left);
}

function collectTypeofEquality(left: Node, right: Node, ctx: FactContext): boolean {
  const lhs = unwrapExpression(left);
  const rhs = unwrapExpression(right);
  const typeofNode = lhs.type === "UnaryExpression" && lhs.operator === "typeof" ? lhs
    : rhs.type === "UnaryExpression" && rhs.operator === "typeof" ? rhs : undefined;
  if (typeofNode === undefined) return false;
  const kind = staticString(typeofNode === lhs ? rhs : lhs);
  if (kind === null) return true;
  const target = resolveTarget(typeofNode.argument, ctx);
  if (target === undefined) return true;
  recordTypeofTarget(target, kind, ctx);
  return true;
}

function recordTypeofTarget(target: TargetRef, kind: string, ctx: FactContext): void {
  if (kind === "function") {
    if (target.kind === "param") ctx.inline.callable = true;
    else ctx.inline.methods.push({ name: target.name, prereq: target.prereq });
    return;
  }
  if (kind === "object" && target.kind === "param") {
    ctx.inline.isObject = true;
    return;
  }
  if (!PRIMITIVE_TYPEOF.has(kind)) return;
  if (target.kind === "param") ctx.inline.paramPrimitive = kind;
  else ctx.inline.primitives.push({ name: target.name, kind, prereq: target.prereq });
}

function effectiveEqualityOp(operator: ESTree.BinaryOperator, negated: boolean): "===" | "==" | "!==" | "!=" | undefined {
  switch (operator) {
    case "===":
      return negated ? "!==" : "===";
    case "==":
      return negated ? "!=" : "==";
    case "!==":
      return negated ? "===" : "!==";
    case "!=":
      return negated ? "==" : "!=";
    default:
      return undefined;
  }
}

function flattenOr(raw: Node): readonly Node[] {
  const node = unwrapExpression(raw);
  return node.type === "LogicalExpression" && node.operator === "||" ? [...flattenOr(node.left), ...flattenOr(node.right)] : [node];
}

function flattenAnd(raw: Node): readonly Node[] {
  const node = unwrapExpression(raw);
  return node.type === "LogicalExpression" && node.operator === "&&" ? [...flattenAnd(node.left), ...flattenAnd(node.right)] : [node];
}

/** The rest of `value === null || rest`, `null === value || rest`, or `rest || value === undefined`. */
function stripNullishDisjuncts(expr: Node, ctx: FactContext): StrippedDisjuncts {
  let allowsNull = false;
  let allowsUndefined = false;
  const branches: Node[] = [];
  for (const part of flattenOr(expr)) {
    const nullish = nullishCheckKind(part, ctx);
    if (nullish !== undefined) {
      allowsNull ||= nullish.allowsNull;
      allowsUndefined ||= nullish.allowsUndefined;
    } else {
      branches.push(part);
    }
  }
  return { allowsNull, allowsUndefined, branches };
}

function nullishCheckKind(raw: Node, ctx: FactContext): NullishFlags | undefined {
  const node = unwrapExpression(raw);
  if (node.type === "LogicalExpression" && node.operator === "||") {
    const left = nullishCheckKind(node.left, ctx);
    const right = nullishCheckKind(node.right, ctx);
    return left !== undefined && right !== undefined
      ? { allowsNull: left.allowsNull || right.allowsNull, allowsUndefined: left.allowsUndefined || right.allowsUndefined }
      : undefined;
  }
  if (node.type !== "BinaryExpression" || (node.operator !== "===" && node.operator !== "==")) return undefined;
  const other = isParamTarget(resolveTarget(node.left, ctx))
    ? unwrapExpression(node.right)
    : isParamTarget(resolveTarget(node.right, ctx))
      ? unwrapExpression(node.left)
      : undefined;
  if (other === undefined) return undefined;
  if (other.type === "Literal" && other.value === null) {
    return { allowsNull: true, allowsUndefined: node.operator === "==" };
  }
  if (isGlobalIdentifier(other, "undefined", ctx.source)) {
    return { allowsNull: node.operator === "==", allowsUndefined: true };
  }
  return undefined;
}

function resolveTarget(raw: Node, ctx: FactContext): TargetRef | undefined {
  const node = unwrapChain(raw);
  if (sameBinding(node, ctx.parameter, ctx.source)) return { kind: "param" };
  if (node.type === "Identifier") {
    const variable = findVariable(ctx.source.getScope(node), node.name);
    return variable === null ? undefined : ctx.aliases.get(variable);
  }
  if (node.type === "MemberExpression") return resolveMemberTarget(node, ctx);
  if (node.type === "CallExpression" && !node.optional) return resolveReflectGet(node, ctx);
  return undefined;
}

function resolveMemberTarget(node: ESTree.MemberExpression, ctx: FactContext): TargetRef | undefined {
  const name = propertyNameOf(node, ctx.source);
  if (name === null) return undefined;
  const obj = unwrapExpression(node.object);
  if (name === "data" && obj.type === "Identifier") {
    const variable = findVariable(ctx.source.getScope(obj), obj.name);
    const parseSchema = variable === null ? undefined : ctx.parseVars.get(variable);
    if (parseSchema !== undefined) return { kind: "param", parseSchema };
  }
  if (name === "value" && obj.type === "CallExpression" && !obj.optional) {
    const descriptorProp = resolveOwnPropertyDescriptor(obj, ctx);
    if (descriptorProp !== undefined) return descriptorProp;
  }
  const owner = resolveTarget(node.object, ctx);
  if (owner?.kind !== "param") return undefined;
  const prereq: GuardPrereq | undefined = owner.parseSchema === undefined
    ? undefined
    : { guards: [], schemas: [], instanceofTypes: [], parseSchema: owner.parseSchema };
  return { kind: "prop", name, prereq };
}

function resolveOwnPropertyDescriptor(call: ESTree.CallExpression, ctx: FactContext): TargetRef | undefined {
  const callee = unwrapExpression(call.callee);
  if (callee.type !== "MemberExpression" || callee.optional ||
    !isGlobalIdentifier(callee.object, "Object", ctx.source) || getPropertyName(callee) !== "getOwnPropertyDescriptor") {
    return undefined;
  }
  const [receiver, key] = call.arguments;
  if (receiver === undefined || receiver.type === "SpreadElement" || key === undefined || key.type === "SpreadElement") {
    return undefined;
  }
  const owner = resolveTarget(receiver, ctx);
  if (owner?.kind !== "param") return undefined;
  const name = staticKeyString(key, ctx.source);
  if (name === null) return undefined;
  const prereq: GuardPrereq | undefined = owner.parseSchema === undefined
    ? undefined
    : { guards: [], schemas: [], instanceofTypes: [], parseSchema: owner.parseSchema };
  return { kind: "prop", name, prereq };
}

function propertyNameOf(member: ESTree.MemberExpression, source: SourceCode): string | null {
  const direct = getPropertyName(member);
  if (direct !== null) return direct;
  return member.computed ? staticKeyString(member.property, source) : null;
}

function staticKeyString(raw: Node, source: SourceCode): string | null {
  const direct = staticString(raw);
  if (direct !== null) return direct;
  const resolved = constantValue(unwrapExpression(raw), source);
  return resolved === undefined ? null : staticString(resolved);
}

function resolveReflectGet(call: ESTree.CallExpression, ctx: FactContext): TargetRef | undefined {
  const callee = unwrapExpression(call.callee);
  if (callee.type !== "MemberExpression" || callee.optional ||
    !isGlobalIdentifier(callee.object, "Reflect", ctx.source) || getPropertyName(callee) !== "get") {
    return undefined;
  }
  const [receiver, key] = call.arguments;
  if (receiver === undefined || receiver.type === "SpreadElement" || key === undefined || key.type === "SpreadElement") {
    return undefined;
  }
  const owner = resolveTarget(receiver, ctx);
  if (owner?.kind !== "param") return undefined;
  const name = staticKeyString(key, ctx.source);
  if (name === null) return undefined;
  const prereq: GuardPrereq | undefined = owner.parseSchema === undefined
    ? undefined
    : { guards: [], schemas: [], instanceofTypes: [], parseSchema: owner.parseSchema };
  return { kind: "prop", name, prereq };
}

function isParamTarget(target: TargetRef | undefined): boolean {
  return target?.kind === "param";
}

function isGlobalIdentifier(raw: Node, name: string, source: SourceCode): boolean {
  const node = unwrapExpression(raw);
  return node.type === "Identifier" && node.name === name &&
    (findVariable(source.getScope(node), name)?.defs.length ?? 0) === 0;
}

/** The parse behind `Schema.safeParse(value).success`, also through a local constant. */
function successfulParse(node: Node, source: SourceCode): ZodParseCandidate | null {
  if (node.type !== "MemberExpression" || getPropertyName(node) !== "success") return null;
  const parse = constantValue(unwrapExpression(node.object), source);
  return parse?.type === "CallExpression" ? zodParseCandidate(parse, source) : null;
}

function functionOf(callback: Node, source: SourceCode): FunctionNode | undefined {
  const declared = callback.type === "Identifier" ? stableFunctionDeclaration(source, callback) : null;
  const owner = declared ?? constantValue(callback, source);
  return owner?.type === "ArrowFunctionExpression" || owner?.type === "FunctionExpression" || owner?.type === "FunctionDeclaration" ? owner : undefined;
}

function constantValue(node: Node, source: SourceCode): Node | undefined {
  if (node.type !== "Identifier") return node;
  const value = stableConstInitializer(source, node)?.value;
  return value === undefined ? undefined : unwrapExpression(value);
}

function sameBinding(node: Node, parameter: Parameter, source: SourceCode): boolean {
  const value = unwrapExpression(node);
  return value.type === "Identifier" && value.name === parameter.name &&
    findVariable(source.getScope(value), value.name)?.defs[0]?.name === parameter;
}

/** What TypeScript knows about a value that passes, or `undefined` when a part of the check has no usable type. */
function proofsOf(env: Env, check: Check): readonly Proof[] | undefined {
  const parts: (readonly Proof[] | undefined)[] = [
    ...check.guards.map((guard) => predicateProofs(env.native, guard)),
    ...check.schemas.map((schema) => acceptedProofs(env, schema)),
    ...check.inline.instanceofTypes.map((ctor) => constructedTypes(env.native, ctor).map((type): Proof => ({ type, caughtFields: undefined, annotatedFields: undefined }))),
  ];
  if (parts.some((known) => known === undefined)) return undefined;
  return deduplicateProofs(parts.flatMap((list) => list ?? []));
}

function deduplicateProofs(items: readonly Proof[]): readonly Proof[] {
  const unique: Proof[] = [];
  const seen = new Set<string>();
  for (const item of items) {
    const caughtKey = item.caughtFields === undefined || item.caughtFields.size === 0
      ? ""
      : [...item.caughtFields].sort().join(",");
    const annotatedKey = item.annotatedFields === undefined || item.annotatedFields.size === 0
      ? ""
      : [...item.annotatedFields.entries()].map(([name, type]) => `${name}=${String(type.id)}`).sort().join(",");
    const key = `${String(item.type.id)}:${caughtKey}:${annotatedKey}`;
    if (!seen.has(key)) {
      seen.add(key);
      unique.push(item);
    }
  }
  return unique;
}

function predicateProofs(native: NativeTypes, guard: Node): readonly Proof[] | undefined {
  const types = predicateTypes(native, guard);
  return types?.map((type) => ({ type, caughtFields: undefined, annotatedFields: undefined }));
}

function constructedTypes({ checker, sync, ...native }: NativeTypes, ctor: Node): readonly Type[] {
  const node = native.node(ctor);
  const type = node === undefined ? undefined : checker.getTypeAtLocation(node);
  if (type === undefined || (type.flags & sync.TypeFlags.Any) !== 0) return [];
  const results: Type[] = [];
  for (const signature of type.getConstructSignatures()) {
    const ret = signature.getReturnType();
    if ((ret.flags & (sync.TypeFlags.Any | sync.TypeFlags.Unknown)) === 0) results.push(ret);
  }
  return results;
}

function predicateTypes({ checker, sync, ...native }: NativeTypes, guard: Node): readonly Type[] | undefined {
  const node = native.node(guard);
  const type = node === undefined ? undefined : checker.getTypeAtLocation(node);
  if (type === undefined || (type.flags & sync.TypeFlags.Any) !== 0) return undefined;
  const guards = type.getCallSignatures().flatMap((signature) => {
    const proven = checker.getTypePredicateOfSignature(signature)?.type;
    return proven === undefined ? [] : [{ type: proven, generic: signature.getTypeParameters().length > 0 }];
  });
  return guards.some(({ generic }) => generic) ? undefined : guards.map((known) => known.type);
}

function acceptedProofs({ native, cache, source }: Env, schema: Node): readonly Proof[] | undefined {
  const { Any, Unknown } = native.sync.TypeFlags;
  if (hasZodCatch(schema, source)) return [];
  const location = native.node(schema);
  const type = location === undefined ? undefined : native.checker.getTypeAtLocation(location);
  if (location === undefined || type === undefined || (type.flags & Any) !== 0) return undefined;
  if (zodSchemaHasCatch(native, type)) return [];
  ensureZodContracts(native, cache, [{ schema: type, location }]);
  const { input, output } = cache.zodContracts.get(type.id) ?? {};
  // `z.ZodType<Draft>` leaves the input unknown, so only its output says what it accepts.
  const accepted = input !== undefined && (input.flags & Unknown) !== 0 ? output : input;
  if (accepted === undefined) return [];
  const caughtFields = zodObjectCaughtFields(native, type);
  const annotatedFields = zodAnnotatedShapeFields(native, cache, type, location);
  return [{
    type: accepted,
    caughtFields: caughtFields.size === 0 ? undefined : caughtFields,
    annotatedFields: annotatedFields.size === 0 ? undefined : annotatedFields,
  }];
}

function zodAnnotatedShapeFields(native: NativeTypes, cache: ZodTypeCache, schemaType: Type, location: ReturnType<NativeTypes["node"]>): ReadonlyMap<string, Type> {
  const annotated = new Map<string, Type>();
  if (location === undefined) return annotated;
  const { Any, Unknown } = native.sync.TypeFlags;
  const shapes: Type[] = [];
  collectZodObjectShapes(native, schemaType, new Set<number>(), shapes);
  for (const shape of shapes) {
    for (const prop of shape.getProperties()) {
      const fieldSchema = native.checker.getTypeOfSymbol(prop);
      if (zodSchemaOrNestedHasCatch(native, fieldSchema, new Set<number>())) continue;
      const defType = zodDefOf(native, fieldSchema);
      if (defType !== undefined && zodDefKind(native, defType) !== undefined) continue;
      ensureZodContracts(native, cache, [{ schema: fieldSchema, location }]);
      const { input, output } = cache.zodContracts.get(fieldSchema.id) ?? {};
      if (input !== undefined && (input.flags & Unknown) !== 0 && output !== undefined && (output.flags & (Unknown | Any)) === 0) {
        annotated.set(prop.name, output);
      }
    }
  }
  return annotated;
}

function zodSchemaHasCatch(native: NativeTypes, type: Type, seen = new Set<number>()): boolean {
  if (seen.has(type.id) || seen.size > MAX_DEPTH) return false;
  seen.add(type.id);
  const name = type.getSymbol()?.name;
  if (name === "ZodCatch" || name === "$ZodCatch" || name === "ZodMiniCatch") return true;
  const defType = zodDefOf(native, type);
  if (defType === undefined) return false;
  const kindName = zodDefKind(native, defType);
  if (kindName === "catch") return true;
  if (kindName === "union") return zodUnionOptionsHaveCatch(native, defType, seen);
  if (kindName === "pipe") {
    const inProp = defType.getProperty("in");
    return inProp !== undefined && zodSchemaHasCatch(native, native.checker.getTypeOfSymbol(inProp), seen);
  }
  if (kindName !== undefined && ZOD_INNER_DEF_TYPES.has(kindName)) {
    const inner = defType.getProperty("innerType");
    return inner !== undefined && zodSchemaHasCatch(native, native.checker.getTypeOfSymbol(inner), seen);
  }
  return false;
}

function zodDefKind(native: NativeTypes, defType: Type): string | undefined {
  const kindProp = defType.getProperty("type");
  const kind = kindProp === undefined ? undefined : native.checker.getTypeOfSymbol(kindProp);
  return kind !== undefined && kind.isStringLiteralType() ? kind.value : undefined;
}

function zodUnionOptionsHaveCatch(native: NativeTypes, defType: Type, seen: Set<number>): boolean {
  const optionsProp = defType.getProperty("options");
  if (optionsProp === undefined) return false;
  const optionsType = native.checker.getTypeOfSymbol(optionsProp);
  if (!optionsType.isTupleType() && !native.checker.isArrayType(optionsType)) return false;
  return native.checker.getTypeArguments(optionsType as TypeReference).some((opt) => zodSchemaHasCatch(native, opt, seen));
}

function zodObjectCaughtFields(native: NativeTypes, type: Type): ReadonlySet<string> {
  const caught = new Set<string>();
  const shapes: Type[] = [];
  collectZodObjectShapes(native, type, new Set<number>(), shapes);
  for (const shape of shapes) {
    for (const prop of shape.getProperties()) {
      if (zodSchemaOrNestedHasCatch(native, native.checker.getTypeOfSymbol(prop), new Set<number>())) caught.add(prop.name);
    }
  }
  return caught;
}

function zodSchemaOrNestedHasCatch(native: NativeTypes, type: Type, seen: Set<number>): boolean {
  if (seen.has(type.id) || seen.size > MAX_DEPTH) return false;
  seen.add(type.id);
  if (zodSchemaHasCatch(native, type)) return true;
  const shapes: Type[] = [];
  collectZodObjectShapes(native, type, new Set<number>(), shapes);
  for (const shape of shapes) {
    if (shape.getProperties().some((prop) => zodSchemaOrNestedHasCatch(native, native.checker.getTypeOfSymbol(prop), seen))) return true;
  }
  const defType = zodDefOf(native, type);
  if (defType === undefined) return false;
  const child = defType.getProperty("element") ?? defType.getProperty("valueType") ?? defType.getProperty("innerType") ?? defType.getProperty("in");
  return child !== undefined && zodSchemaOrNestedHasCatch(native, native.checker.getTypeOfSymbol(child), seen);
}

function collectZodObjectShapes(native: NativeTypes, type: Type, seen: Set<number>, out: Type[]): void {
  if (seen.has(type.id) || seen.size > MAX_DEPTH) return;
  seen.add(type.id);
  const shapeProp = type.getProperty("shape");
  if (shapeProp !== undefined) {
    out.push(native.checker.getTypeOfSymbol(shapeProp));
    return;
  }
  const defType = zodDefOf(native, type);
  if (defType === undefined) return;
  const defShape = defType.getProperty("shape");
  if (defShape !== undefined) {
    out.push(native.checker.getTypeOfSymbol(defShape));
    return;
  }
  if (zodDefKind(native, defType) === "intersection") {
    const left = defType.getProperty("left");
    const right = defType.getProperty("right");
    if (left !== undefined) collectZodObjectShapes(native, native.checker.getTypeOfSymbol(left), seen, out);
    if (right !== undefined) collectZodObjectShapes(native, native.checker.getTypeOfSymbol(right), seen, out);
    return;
  }
  const next = defType.getProperty("in") ?? defType.getProperty("innerType");
  if (next !== undefined) collectZodObjectShapes(native, native.checker.getTypeOfSymbol(next), seen, out);
}

function zodDefOf(native: NativeTypes, type: Type): Type | undefined {
  const internals = type.getProperty("_zod");
  if (internals === undefined) return undefined;
  const zodObj = native.checker.getTypeOfSymbol(internals);
  const def = zodObj.getProperty("def");
  return def === undefined ? undefined : native.checker.getTypeOfSymbol(def);
}

function hasZodCatch(raw: Node, source: SourceCode, seen = new Set<Node>()): boolean {
  const node = constantValue(unwrapExpression(raw), source) ?? unwrapExpression(raw);
  if (seen.has(node)) return false;
  seen.add(node);
  if (node.type !== "CallExpression") return false;
  if (zodFactory(node.callee, source) === "catch") return true;
  const callee = unwrapExpression(node.callee);
  if (callee.type !== "MemberExpression") return false;
  const method = getPropertyName(callee);
  if (method === "catch") return true;
  return method !== null && CATCH_TRANSPARENT_METHODS.has(method) && hasZodCatch(callee.object, source, seen);
}

function provesProof(env: Env, proof: Proof, target: Type): boolean {
  return proves(env, proof.type, target, { pairs: new Map(), depth: 0 }, proof.caughtFields);
}

/** Whether every claim of `target` follows from `source`. Unlike assignability, `any` and a field that `source` leaves out prove nothing. */
function proves(
  env: Env,
  source: Type,
  target: Type,
  { pairs, depth }: Walk = { pairs: new Map(), depth: 0 },
  caughtFields?: ReadonlySet<string>,
): boolean {
  const { native } = env;
  const { Any, Unknown, NonPrimitive } = native.sync.TypeFlags;
  const hasCaught = caughtFields !== undefined && caughtFields.size > 0;
  if ((target.flags & Unknown) !== 0 || (!hasCaught && source.id === target.id)) return true;
  if ((source.flags & (Any | NonPrimitive)) !== 0) return false;
  const key = hasCaught ? `${String(source.id)}:${String(target.id)}:c` : `${String(source.id)}:${String(target.id)}`;
  const known = pairs.get(key) ?? (pairs.size > MAX_TYPES || depth > MAX_DEPTH ? true : undefined);
  if (known !== undefined) return known;
  // A recursive type meets its own pair again, which holds unless something else fails.
  pairs.set(key, true);
  const result = provesParts(env, source, target, { pairs, depth: depth + 1 }, caughtFields);
  pairs.set(key, result);
  return result;
}

function provesParts(env: Env, source: Type, target: Type, walk: Walk, caughtFields?: ReadonlySet<string>): boolean {
  const { native, cache } = env;
  const { Object: ObjectFlag, Intersection } = native.sync.TypeFlags;
  if (source.isUnionType()) return source.getTypes().every((member) => proves(env, member, target, walk, caughtFields));
  const assignable = cachedIsAssignable(native, cache, source, target);
  const [given, wanted] = indexTypes(native, native.sync.IndexKind.Number, source, target);
  if (target.isUnionType()) {
    // One object can cover a discriminated union that no single member accepts.
    return target.getTypes().some((member) => proves(env, source, member, walk, caughtFields)) || (assignable && given === undefined &&
      target.getProperties().every((property) => provesField(env, source, property, walk, caughtFields)));
  }
  if ([source, target].some((type) => (type.flags & (ObjectFlag | Intersection)) === 0)) return assignable;
  if ((target.getCallSignatures().length > 0 || target.getConstructSignatures().length > 0) && !assignable) return false;
  if (given !== undefined && wanted !== undefined) return (assignable || !target.isTupleType()) && proves(env, given, wanted, walk);
  const [value, wantedValue] = indexTypes(native, native.sync.IndexKind.String, source, target);
  if (wantedValue !== undefined && !(value === undefined ? assignable : proves(env, value, wantedValue, walk))) return false;
  return target.getProperties().every((property) => provesField(env, source, property, walk, caughtFields));
}

function indexTypes({ checker }: NativeTypes, kind: IndexKind, ...types: readonly Type[]): readonly (Type | undefined)[] {
  return types.map((type) => checker.getIndexInfoOfType(type, kind)?.valueType);
}

function provesField(env: Env, source: Type, property: TsSymbol, walk?: Walk, caughtFields?: ReadonlySet<string>): boolean {
  const { checker, sync } = env.native;
  const { Unknown, Undefined, Never } = sync.TypeFlags;
  const wanted = checker.getTypeOfSymbol(property);
  if ((wanted.flags & (Unknown | Undefined)) !== 0) return true;
  if (caughtFields?.has(property.name) === true) return false;
  const own = source.getProperty(property.name);
  const optional = (property.flags & sync.SymbolFlags.Optional) !== 0;
  const rest = optional ? checker.getIndexInfoOfType(source, sync.IndexKind.String)?.valueType : undefined;
  const given = own === undefined ? rest : checker.getTypeOfSymbol(own);
  // The input of `z.object({})` is `Record<string, never>`.
  return given !== undefined && (given.flags & Never) === 0 && proves(env, given, wanted, walk);
}

function dataGap(env: Env, target: Type, proofs: readonly Proof[], { refined, words }: { readonly refined: boolean; readonly words: ReadonlySet<string> }): Finding | undefined {
  if (testsVersion(env.native, target, proofs, words)) return undefined;
  const fields = unprovenFields(env, target, proofs);
  const informative = proofs.filter((proof) => isInformativeDataProof(env.native, proof.type, target));
  // TypeScript cannot join several proofs, nor see that a test covers a brand or a template.
  if (informative.length > (refined ? 0 : 1) && fields?.some(({ absent, unmergeable }) => absent || (!refined && unmergeable)) !== true) return undefined;
  const named = (fields ?? []).filter(({ name }) => !words.has(name)).slice(0, MAX_NAMED_FIELDS).map(({ name }) => `\`${name}\``);
  return { messageId: "unproven", fields: named.length === 0 ? "" : `, for example ${named.join(" or ")}` };
}

function isInformativeDataProof(native: NativeTypes, proof: Type, target: Type): boolean {
  const { checker, sync } = native;
  const { Null, Undefined, Object: ObjectFlag, Intersection } = sync.TypeFlags;
  const targetObjects = unionMembers(target).filter((member) =>
    (member.flags & (Null | Undefined)) === 0 &&
    (member.flags & (ObjectFlag | Intersection)) !== 0 &&
    !member.isTupleType() &&
    !checker.isArrayType(member) &&
    member.getProperties().length > 0,
  );
  if (targetObjects.length === 0) return true;
  return targetObjects.some((obj) => obj.getProperties().some((prop) =>
    unionMembers(proof).some((member) => member.getProperty(prop.name) !== undefined),
  ));
}

function wordsOf(argument: Node | undefined, source: SourceCode): ReadonlySet<string> {
  return new Set(argument === undefined ? [] : source.getText(functionOf(unwrapExpression(argument), source) ?? argument).match(/[\w$]+/gu));
}

/** The app's own saved state: its version decides whether to keep it, and a full schema would replace it with a fresh state. */
function testsVersion({ checker, sync }: NativeTypes, target: Type, proofs: readonly Proof[], words: ReadonlySet<string>): boolean {
  const { StringLiteral, NumberLiteral } = sync.TypeFlags;
  return unionMembers(target).some((member) => member.getProperty("version") !== undefined) &&
    (words.has("version") || proofs.some((proof) => {
      if (proof.caughtFields?.has("version") === true) return false;
      const version = proof.type.getProperty("version");
      return version !== undefined && (checker.getTypeOfSymbol(version).flags & (StringLiteral | NumberLiteral)) !== 0;
    }));
}

/** The claims of plain data that `z.object` and its siblings can describe; `undefined` for anything else. */
function plainShape(native: NativeTypes, type: Type, shape: Shape = { claims: false, refined: false }, seen = new Set<number>(), depth = 0): Shape | undefined {
  if (seen.has(type.id)) return shape;
  seen.add(type.id);
  const { Null, Undefined, Unknown, NonPrimitive } = native.sync.TypeFlags;
  const leaf = type.isUnionType() ? undefined : leafKind(native, type);
  shape.refined ||= leaf === "refined";
  shape.claims ||= leaf !== undefined && (type.flags & (Null | Undefined)) === 0;
  if (leaf !== undefined || (type.flags & (Unknown | NonPrimitive)) !== 0) return shape;
  const parts = seen.size > MAX_TYPES || depth > MAX_DEPTH ? undefined : partsOf(native, type);
  return parts?.every((part) => plainShape(native, part, shape, seen, depth + 1) !== undefined) === true ? shape : undefined;
}

/** The types one level below, or `undefined` when `type` is not plain data. */
function partsOf(native: NativeTypes, type: Type): readonly Type[] | undefined {
  const { checker, file, sync } = native;
  if (type.isUnionType()) return type.getTypes();
  if (type.isTupleType() || checker.isArrayType(type)) return checker.getTypeArguments(type as TypeReference);
  const owners = type.isIntersectionType() ? type.getTypes() : [type];
  // The symbol of a mapped type such as `Pick` or `z.infer` is the helper's; its properties lead back to the data.
  const own = owners.every((owner) => (owner.flags & sync.TypeFlags.Object) !== 0 &&
    (((owner as ObjectType).objectFlags & sync.ObjectFlags.Mapped) !== 0 || !foreign(native, owner.getSymbol())));
  if (!own || type.getCallSignatures().length > 0) return undefined;
  const properties = type.getProperties();
  // A field with a unique symbol as its key is a brand.
  if (properties.some((property) => property.name.startsWith("__@") || foreign(native, property))) return undefined;
  return [...file.batch(properties.map((property) => checker.getTypeOfSymbol.gen(property))), ...checker.getIndexInfosOfType(type).map((info) => info.valueType)];
}

/** A leaf that JSON-like data can hold: `scalar`, or `refined` for a branded primitive or a template literal. */
function leafKind({ sync }: NativeTypes, type: Type): "scalar" | "refined" | undefined {
  const flags = sync.TypeFlags;
  if ((type.flags & flags.TemplateLiteral) !== 0) return "refined";
  const scalar = flags.StringLike | flags.NumberLike | flags.BigIntLike | flags.BooleanLike | flags.ESSymbolLike | flags.Null | flags.Undefined;
  if ((type.flags & scalar) !== 0) return "scalar";
  return type.isIntersectionType() && type.getTypes().some((part) => (part.flags & scalar) !== 0) ? "refined" : undefined;
}

/** A class, or a declaration of an installed package or the TypeScript library. */
function foreign({ sync }: NativeTypes, symbol: TsSymbol | undefined): boolean {
  return symbol !== undefined && ((symbol.flags & sync.SymbolFlags.Class) !== 0 ||
    symbol.declarations.some(({ path }) => path.replaceAll("\\", "/").includes("/node_modules/")));
}

/** The fields of a single object type that no proof covers. */
function unprovenFields(
  env: Env, target: Type, proofs: readonly Proof[],
): readonly { readonly name: string; readonly absent: boolean; readonly unmergeable: boolean }[] | undefined {
  const { checker, sync } = env.native;
  const { Any, Unknown, Null, Undefined, Object: ObjectFlag, Intersection } = sync.TypeFlags;
  const [object, ...others] = unionMembers(target).filter((member) => (member.flags & (Null | Undefined)) === 0);
  if (object === undefined || others.length > 0 || object.isTupleType() || checker.isArrayType(object)) return undefined;
  return object.getProperties().filter((property) => !proofs.some((proof) => provesField(env, proof.type, property, undefined, proof.caughtFields))).map((property) => {
    const given = proofs
      .filter((proof) => proof.caughtFields?.has(property.name) !== true)
      .flatMap((proof) => proof.type.getProperty(property.name) ?? [])
      .map((symbol) => checker.getTypeOfSymbol(symbol));
    const concrete = given.filter((type) => (type.flags & (Any | Unknown)) === 0);
    const absent = concrete.length === 0;
    const unmergeable = !absent && (concrete.length < 2 || !concrete.every((type) => (type.flags & (ObjectFlag | Intersection)) !== 0));
    return { name: property.name, absent, unmergeable };
  });
}

function typeText(node: ESTree.CallExpression, source: SourceCode): string {
  const [typeNode] = node.typeArguments?.params ?? [];
  return typeNode === undefined ? "" : source.getText(typeNode).replaceAll(/\s+/gu, " ");
}

function callableTarget(native: NativeTypes, target: Type): boolean {
  const { Null, Undefined } = native.sync.TypeFlags;
  const nonNull = unionMembers(target).filter((member) => (member.flags & (Null | Undefined)) === 0);
  return nonNull.length > 0 && nonNull.every((member) => isCallableType(native, member));
}

function callableGap(env: Env, target: Type, check: Check, proofs: readonly Proof[]): Finding | undefined {
  if (!nullabilityOk(env.native, target, check)) {
    return { messageId: "unprovenCallable", fields: "" };
  }
  const branches = check.branches !== undefined && check.branches.length > 0 ? check.branches : [check];
  for (const branch of branches) {
    const branchProofs = branch === check ? proofs : proofsOf(env, branch);
    if (branchProofs === undefined) return undefined;
    const gap = singleBranchCallableGap(env, target, branch, branchProofs);
    if (gap !== undefined) return gap;
  }
  return undefined;
}

function singleBranchCallableGap(env: Env, target: Type, check: Check, proofs: readonly Proof[]): Finding | undefined {
  if (!check.inline.callable && !proofs.some((proof) => provesCallable(env, proof.type, target))) {
    return { messageId: "unprovenCallable", fields: "" };
  }
  const { Null, Undefined } = env.native.sync.TypeFlags;
  const specs: BindingSpec[] = [];
  for (const member of unionMembers(target)) {
    if ((member.flags & (Null | Undefined)) !== 0) continue;
    const spec = callableMemberSpec(env.native, member);
    if (spec === undefined) return undefined;
    specs.push(spec);
  }
  if (specs.length === 0) return undefined;
  const missing = bestMissingParts(env, target, specs, check, proofs, true);
  if (missing === undefined || (missing.methods.length === 0 && missing.dataFields.length === 0)) return undefined;
  const named = [...missing.methods, ...missing.dataFields].slice(0, MAX_NAMED_FIELDS).map(({ name }) => `\`${name}\``);
  return { messageId: "unprovenCallableProperties", fields: named.length === 0 ? "" : `, for example ${named.join(" or ")}` };
}

function callableMemberSpec(native: NativeTypes, member: Type): BindingSpec | undefined {
  if (isGlobalFunction(native, member)) return undefined;
  const spec = collectMemberProperties(native, member, true);
  return spec.methods.length > 0 || spec.nullableMethods.length > 0 || spec.dataFields.length > 0 ? spec : undefined;
}

function provesCallable(env: Env, source: Type, target: Type): boolean {
  const { Any, Unknown, Never, Null, Undefined } = env.native.sync.TypeFlags;
  if ((source.flags & (Any | Unknown | Never)) !== 0) return false;
  const members = unionMembers(source);
  return members.length > 0 && members.every((member) =>
    isCallableType(env.native, member) ||
    ((member.flags & (Null | Undefined)) !== 0 && cachedIsAssignable(env.native, env.cache, member, target)),
  );
}

function isAllCallable(native: NativeTypes, type: Type): boolean {
  const members = unionMembers(type);
  return members.length > 0 && members.every((member) => isCallableType(native, member));
}

function isCallableType(native: NativeTypes, type: Type): boolean {
  const { Any, Unknown, Never } = native.sync.TypeFlags;
  if ((type.flags & (Any | Unknown | Never)) !== 0) return false;
  return type.getCallSignatures().length > 0 || type.getConstructSignatures().length > 0 || isGlobalFunction(native, type);
}

function isGlobalFunction({ sync }: NativeTypes, type: Type): boolean {
  const symbol = type.getSymbol();
  if (symbol?.name !== "Function" || (symbol.flags & sync.SymbolFlags.Class) !== 0) return false;
  return symbol.declarations.some(({ path }) => /(?:^|\/)lib\.es[^/]*\.d\.ts$/u.test(path.replaceAll("\\", "/")));
}

function bindingGap(
  env: Env,
  target: Type,
  argument: Node | undefined,
  check: Check,
  proofs: readonly Proof[],
): Finding | undefined {
  const { Null, Undefined } = env.native.sync.TypeFlags;
  const nonNull = unionMembers(target).filter((member) => (member.flags & (Null | Undefined)) === 0);
  if (nonNull.length === 0) return undefined;
  const specs: BindingSpec[] = [];
  for (const member of nonNull) {
    const spec = bindingSpec(env.native, member);
    if (spec === undefined) return undefined;
    specs.push(spec);
  }
  if (isOpaqueExternalCheck(env.native, target, argument, check, proofs, env.source) && isAmbientConstructibleTarget(env.native, nonNull)) {
    return undefined;
  }
  const [firstSpec] = specs;
  if (firstSpec === undefined) return undefined;
  if (!nullabilityOk(env.native, target, check)) {
    return formatBindingFinding(missingPartsFor(env, target, firstSpec, check, proofs, false));
  }
  const branches = check.branches !== undefined && check.branches.length > 0 ? check.branches : [check];
  for (const branch of branches) {
    const branchProofs = branch === check ? proofs : proofsOf(env, branch);
    if (branchProofs === undefined) return undefined;
    const gap = bindingSpecsGap(env, target, specs, branch, branchProofs, false);
    if (gap !== undefined) return gap;
  }
  return undefined;
}

function isOpaqueExternalCheck(
  native: NativeTypes,
  target: Type,
  argument: Node | undefined,
  check: Check,
  proofs: readonly Proof[],
  source: SourceCode,
): boolean {
  if (argument === undefined || check === UNCHECKED || !nullabilityOk(native, target, check) ||
    proofs.length > 0 || check.schemas.length > 0 || hasAnyInlineProof(check)) {
    return false;
  }
  const callback = unwrapExpression(argument);
  if (functionOf(callback, source) === undefined) return !isBuiltinGlobalCallee(callback, source);
  const branches = check.branches !== undefined && check.branches.length > 0 ? check.branches : [check];
  return branches.every((branch) =>
    branch.schemas.length === 0 && !hasAnyInlineProof(branch) &&
    branch.guards.slice(1).some((callee) => {
      const targetCallee = unwrapExpression(callee);
      return functionOf(targetCallee, source) === undefined && !isBuiltinGlobalCallee(targetCallee, source);
    }),
  );
}

function isBuiltinGlobalCallee(raw: Node, source: SourceCode): boolean {
  const node = unwrapExpression(raw);
  if (node.type === "Identifier") {
    return BUILTIN_GLOBAL_FUNCTIONS.has(node.name) && (findVariable(source.getScope(node), node.name)?.defs.length ?? 0) === 0;
  }
  if (node.type === "MemberExpression") {
    const root = unwrapExpression(node.object);
    return root.type === "Identifier" && BUILTIN_GLOBAL_OBJECTS.has(root.name) &&
      (findVariable(source.getScope(root), root.name)?.defs.length ?? 0) === 0;
  }
  return false;
}

function isAmbientConstructibleTarget(native: NativeTypes, members: readonly Type[]): boolean {
  return members.every((member) => {
    const symbol = member.getSymbol();
    if (symbol === undefined || (symbol.flags & native.sync.SymbolFlags.Value) === 0) return false;
    return native.checker.getTypeOfSymbol(symbol).getConstructSignatures().length > 0;
  });
}

function bindingSpecsGap(
  env: Env,
  target: Type,
  specs: readonly BindingSpec[],
  check: Check,
  proofs: readonly Proof[],
  assumeObject: boolean,
): Finding | undefined {
  if (proofs.some((proof) => unionProofProvesBindingSpecs(env, target, specs, proof))) return undefined;
  const best = bestMissingParts(env, target, specs, check, proofs, assumeObject);
  if (best === undefined || (best.methods.length === 0 && best.dataFields.length === 0)) return undefined;
  return formatBindingFinding(best);
}

function unionProofProvesBindingSpecs(env: Env, target: Type, specs: readonly BindingSpec[], proof: Proof): boolean {
  const { Null, Undefined } = env.native.sync.TypeFlags;
  const members = unionMembers(proof.type);
  if (members.length < 2) return false;
  return members.every((member) => {
    if ((member.flags & (Null | Undefined)) !== 0) return cachedIsAssignable(env.native, env.cache, member, target);
    const singleProof: Proof = { type: member, caughtFields: proof.caughtFields, annotatedFields: proof.annotatedFields };
    return specs.some((spec) => {
      const missing = missingPartsFor(env, target, spec, UNCHECKED, [singleProof], false);
      return missing !== undefined && missing.methods.length === 0 && missing.dataFields.length === 0;
    });
  });
}

function bestMissingParts(
  env: Env,
  target: Type,
  specs: readonly BindingSpec[],
  check: Check,
  proofs: readonly Proof[],
  assumeObject: boolean,
): MissingBindingParts | undefined {
  let best: MissingBindingParts | undefined;
  for (const spec of specs) {
    const missing = missingPartsFor(env, target, spec, check, proofs, assumeObject);
    if (missing === undefined || (missing.methods.length === 0 && missing.dataFields.length === 0)) return missing;
    if (best === undefined || missing.methods.length + missing.dataFields.length < best.methods.length + best.dataFields.length) {
      best = missing;
    }
  }
  return best;
}

function missingPartsFor(
  env: Env,
  target: Type,
  spec: BindingSpec,
  check: Check,
  proofs: readonly Proof[],
  assumeObject: boolean,
): MissingBindingParts | undefined {
  const propertyProofs = resolvePropertyProofs(env, check.inline.propertyChecks);
  if (propertyProofs === undefined) return undefined;
  const hasObjectProof = assumeObject || (check.inline.isObject && check.inline.isNonNull) ||
    proofs.some((proof) => isNonNullObjectType(env.native, proof.type));
  const methods = [
    ...spec.methods.filter((method) => !methodProven(env, method, target, proofs, hasObjectProof, check.inline, propertyProofs)),
    ...spec.nullableMethods.filter((method) => !nullableMethodProven(env, method, target, proofs, hasObjectProof, check.inline, propertyProofs)),
  ];
  const dataFields = [
    ...spec.dataFields.filter((field) => !dataFieldProven(env, field, target, proofs, hasObjectProof, check.inline, propertyProofs)),
    ...spec.optionalDataFields.filter((field) => !optionalDataFieldSound(env, field, target, proofs)),
  ];
  return { methods, dataFields };
}

function formatBindingFinding(missing: MissingBindingParts | undefined): Finding {
  const methods = missing?.methods ?? [];
  const dataFields = missing?.dataFields ?? [];
  const messageId = methods.length === 0 && dataFields.length > 0 ? "unprovenBindingFields" : "unprovenBinding";
  const ordered = messageId === "unprovenBindingFields" ? dataFields : [...methods, ...dataFields];
  const named = ordered.slice(0, MAX_NAMED_FIELDS).map(({ name }) => `\`${name}\``);
  return { messageId, fields: named.length === 0 ? "" : `, for example ${named.join(" or ")}` };
}

function bindingSpec(native: NativeTypes, member: Type): BindingSpec | undefined {
  const { checker, sync } = native;
  const { Any, Unknown, Never, TypeParameter, Object: ObjectFlag, Intersection } = sync.TypeFlags;
  if ((member.flags & (ObjectFlag | Intersection)) === 0 || member.isTupleType() || checker.isArrayType(member) || isCallableType(native, member)) {
    return undefined;
  }
  const owners = member.isIntersectionType() ? member.getTypes() : [member];
  if (owners.some((owner) => (owner.flags & (Any | Unknown | Never | TypeParameter)) !== 0 || isClassInstance(native, owner.getSymbol()))) {
    return undefined;
  }
  const collected = collectMemberProperties(native, member, false);
  const hasMethods = collected.methods.length > 0 || collected.nullableMethods.length > 0;
  if (hasMethods) return collected;
  return collected.hasOptionalMethod && collected.dataFields.length > 0 ? collected : undefined;
}

function collectMemberProperties(
  native: NativeTypes,
  member: Type,
  skipFunctionProto: boolean,
): BindingSpec & { readonly hasOptionalMethod: boolean } {
  const { checker, sync } = native;
  const methods: TsSymbol[] = [];
  const nullableMethods: TsSymbol[] = [];
  const dataFields: TsSymbol[] = [];
  const optionalDataFields: TsSymbol[] = [];
  let hasOptionalMethod = false;
  for (const property of member.getProperties()) {
    if (property.name.startsWith("__@")) continue;
    const propType = checker.getTypeOfSymbol(property);
    if (skipFunctionProto && isUnnarrowedFunctionProtoProp(native, property.name, propType)) continue;
    if ((property.flags & sync.SymbolFlags.Optional) !== 0) {
      if (isAllCallable(native, propType) || isNullableCallable(native, propType)) hasOptionalMethod = true;
      else if (plainShape(native, propType)?.claims === true) optionalDataFields.push(property);
      continue;
    }
    if (isAllCallable(native, propType)) methods.push(property);
    else if (isNullableCallable(native, propType)) nullableMethods.push(property);
    else if (plainShape(native, propType)?.claims === true) dataFields.push(property);
  }
  return { methods, nullableMethods, dataFields, optionalDataFields, hasOptionalMethod };
}

function isUnnarrowedFunctionProtoProp({ sync }: NativeTypes, name: string, propType: Type): boolean {
  if (!FUNCTION_PROTOTYPE_KEYS.has(name)) return false;
  if (name === "name") return (propType.flags & sync.TypeFlags.String) !== 0;
  if (name === "length") return (propType.flags & sync.TypeFlags.Number) !== 0;
  return true;
}

function isNullableCallable(native: NativeTypes, type: Type): boolean {
  const { Null, Undefined } = native.sync.TypeFlags;
  const members = unionMembers(type);
  const nonNull = members.filter((member) => (member.flags & (Null | Undefined)) === 0);
  return nonNull.length > 0 && nonNull.length < members.length && nonNull.every((member) => isCallableType(native, member));
}

function isClassInstance(native: NativeTypes, symbol: TsSymbol | undefined): boolean {
  if (symbol === undefined) return false;
  if ((symbol.flags & native.sync.SymbolFlags.Class) !== 0) return true;
  const paths = symbol.declarations.map(({ path }) => path.replaceAll("\\", "/"));
  if (paths.some((path) => /\/lib\.es[^/]*\.d\.ts$/u.test(path))) return true;
  if (paths.some((path) => /\/lib\.[^/]*\.d\.ts$/u.test(path)) && (symbol.flags & native.sync.SymbolFlags.Value) !== 0) {
    const valueType = native.checker.getTypeOfSymbol(symbol);
    if (valueType.getConstructSignatures().some((signature) => signature.getParameters().length > 0)) return true;
  }
  return false;
}

function isNonNullObjectType({ sync }: NativeTypes, type: Type): boolean {
  const { Any, Unknown, Never, Null, Undefined, Object: ObjectFlag, NonPrimitive, Intersection } = sync.TypeFlags;
  const primitive = sync.TypeFlags.StringLike | sync.TypeFlags.NumberLike | sync.TypeFlags.BigIntLike |
    sync.TypeFlags.BooleanLike | sync.TypeFlags.ESSymbolLike | Null | Undefined;
  const members = unionMembers(type);
  return members.length > 0 && members.every((member) => {
    if ((member.flags & (Any | Unknown | Never | Null | Undefined)) !== 0) return false;
    if ((member.flags & Intersection) !== 0 && member.isIntersectionType()) {
      const parts = member.getTypes();
      return !parts.some((part) => (part.flags & primitive) !== 0) &&
        parts.some((part) => (part.flags & (ObjectFlag | NonPrimitive)) !== 0);
    }
    return (member.flags & (ObjectFlag | NonPrimitive)) !== 0;
  });
}

function prereqProvesObject(env: Env, prereq: GuardPrereq | undefined): boolean {
  if (prereq === undefined) return true;
  if (prereq.parseSchema !== undefined) return parseSchemaPreservesIdentity(env.native, prereq.parseSchema);
  for (const guard of prereq.guards) {
    const types = predicateTypes(env.native, guard);
    if (types !== undefined && types.some((type) => isNonNullObjectType(env.native, type))) return true;
  }
  for (const schema of prereq.schemas) {
    const proofs = acceptedProofs(env, schema);
    if (proofs !== undefined && proofs.some((proof) => isNonNullObjectType(env.native, proof.type))) return true;
  }
  return prereq.instanceofTypes.some((ctor) =>
    constructedTypes(env.native, ctor).some((type) => isNonNullObjectType(env.native, type)),
  );
}

function parseSchemaPreservesIdentity(native: NativeTypes, schemaNode: Node): boolean {
  const location = native.node(schemaNode);
  const type = location === undefined ? undefined : native.checker.getTypeAtLocation(location);
  if (type === undefined || (type.flags & native.sync.TypeFlags.Any) !== 0) return false;
  const defType = zodDefOf(native, type);
  const kind = defType === undefined ? undefined : zodDefKind(native, defType);
  return kind === undefined || !ZOD_NON_IDENTITY_DEF_TYPES.has(kind);
}

interface ResolvedPropertyProof {
  readonly types: readonly Type[];
  readonly allowsNull: boolean;
  readonly allowsUndefined: boolean;
  readonly prereq: GuardPrereq | undefined;
}

function resolvePropertyProofs(env: Env, checks: readonly PropertyCheck[]): ReadonlyMap<string, readonly ResolvedPropertyProof[]> | undefined {
  const map = new Map<string, ResolvedPropertyProof[]>();
  for (const entry of checks) {
    const types = entry.schema !== undefined
      ? acceptedProofs(env, entry.schema)?.map((proof) => proof.type)
      : entry.guard !== undefined
        ? predicateTypes(env.native, entry.guard)
        : entry.instanceofCtor !== undefined
          ? constructedTypes(env.native, entry.instanceofCtor)
          : [];
    if (types === undefined) return undefined;
    const item: ResolvedPropertyProof = {
      types,
      allowsNull: entry.allowsNull ?? false,
      allowsUndefined: entry.allowsUndefined ?? false,
      prereq: entry.prereq,
    };
    const existing = map.get(entry.property);
    if (existing === undefined) map.set(entry.property, [item]);
    else existing.push(item);
  }
  return map;
}

function methodProven(
  env: Env,
  method: TsSymbol,
  target: Type,
  proofs: readonly Proof[],
  hasObjectProof: boolean,
  inline: InlineProof,
  propertyProofs: ReadonlyMap<string, readonly ResolvedPropertyProof[]>,
): boolean {
  if (proofs.some((proof) => provesMethod(env, proof, target, method.name))) return true;
  if (!hasObjectProof) return false;
  if (inline.methods.some((fact) => fact.name === method.name && prereqProvesObject(env, fact.prereq))) return true;
  const entries = propertyProofs.get(method.name) ?? [];
  return entries.some((entry) =>
    !entry.allowsNull && !entry.allowsUndefined && prereqProvesObject(env, entry.prereq) &&
    entry.types.some((type) => isAllCallable(env.native, type)),
  );
}

function nullableMethodProven(
  env: Env,
  method: TsSymbol,
  target: Type,
  proofs: readonly Proof[],
  hasObjectProof: boolean,
  inline: InlineProof,
  propertyProofs: ReadonlyMap<string, readonly ResolvedPropertyProof[]>,
): boolean {
  const wanted = env.native.checker.getTypeOfSymbol(method);
  if (proofs.some((proof) => provesNullableMethod(env, proof, target, wanted, method.name))) return true;
  if (!hasObjectProof) return false;
  if (inline.methods.some((fact) => fact.name === method.name && prereqProvesObject(env, fact.prereq)) ||
    inline.literalExprs.some((fact) => fact.name === method.name && prereqProvesObject(env, fact.prereq) && provesInlineExpr(env, fact.expr, wanted))) {
    return true;
  }
  const entries = propertyProofs.get(method.name) ?? [];
  return entries.some((entry) =>
    nullabilityOk(env.native, wanted, entry) && prereqProvesObject(env, entry.prereq) &&
    entry.types.some((type) => provesCallable(env, type, wanted)),
  );
}

function provesNullableMethod(env: Env, proof: Proof, target: Type, wanted: Type, name: string): boolean {
  const { checker, sync } = env.native;
  const { Any, Unknown, Never, Null, Undefined, Object: ObjectFlag, Intersection } = sync.TypeFlags;
  if (proof.caughtFields?.has(name) === true || (proof.type.flags & (Any | Unknown | Never)) !== 0) return false;
  const annotated = proof.annotatedFields?.get(name);
  let hasObject = false;
  for (const member of unionMembers(proof.type)) {
    if ((member.flags & (Null | Undefined)) !== 0) {
      if (!cachedIsAssignable(env.native, env.cache, member, target)) return false;
      continue;
    }
    if ((member.flags & (ObjectFlag | Intersection)) === 0) return false;
    const prop = member.getProperty(name);
    if (annotated !== undefined && prop !== undefined) {
      if (!provesCallable(env, annotated, wanted)) return false;
      hasObject = true;
      continue;
    }
    if (prop === undefined || (prop.flags & sync.SymbolFlags.Optional) !== 0 || !provesCallable(env, checker.getTypeOfSymbol(prop), wanted)) {
      return false;
    }
    hasObject = true;
  }
  return hasObject;
}

function provesMethod(env: Env, proof: Proof, target: Type, name: string): boolean {
  const { checker, sync } = env.native;
  const { Any, Unknown, Never, Null, Undefined, Object: ObjectFlag, Intersection } = sync.TypeFlags;
  if (proof.caughtFields?.has(name) === true || (proof.type.flags & (Any | Unknown | Never)) !== 0) return false;
  const annotated = proof.annotatedFields?.get(name);
  let hasObject = false;
  for (const member of unionMembers(proof.type)) {
    if ((member.flags & (Null | Undefined)) !== 0) {
      if (!cachedIsAssignable(env.native, env.cache, member, target)) return false;
      continue;
    }
    if ((member.flags & (ObjectFlag | Intersection)) === 0) return false;
    const prop = member.getProperty(name);
    if (annotated !== undefined && prop !== undefined) {
      if (!isAllCallable(env.native, annotated)) return false;
      hasObject = true;
      continue;
    }
    if (prop === undefined || (prop.flags & sync.SymbolFlags.Optional) !== 0 || !isAllCallable(env.native, checker.getTypeOfSymbol(prop))) {
      return false;
    }
    hasObject = true;
  }
  return hasObject;
}

function dataFieldProven(
  env: Env,
  field: TsSymbol,
  target: Type,
  proofs: readonly Proof[],
  hasObjectProof: boolean,
  inline: InlineProof,
  propertyProofs: ReadonlyMap<string, readonly ResolvedPropertyProof[]>,
): boolean {
  if (proofs.some((proof) => provesBindingField(env, proof, target, field))) return true;
  if (!hasObjectProof) return false;
  const wanted = env.native.checker.getTypeOfSymbol(field);
  if (inline.primitives.some((fact) => fact.name === field.name && prereqProvesObject(env, fact.prereq) && provesInlinePrimitive(env.native, fact.kind, wanted)) ||
    inline.literalExprs.some((fact) => fact.name === field.name && prereqProvesObject(env, fact.prereq) && provesInlineExpr(env, fact.expr, wanted)) ||
    inline.literalExprSets.some((fact) => fact.name === field.name && prereqProvesObject(env, fact.prereq) && fact.exprs.length > 0 && fact.exprs.every((expr) => provesInlineExpr(env, expr, wanted)))) {
    return true;
  }
  const entries = propertyProofs.get(field.name) ?? [];
  return entries.some((entry) =>
    nullabilityOk(env.native, wanted, entry) && prereqProvesObject(env, entry.prereq) &&
    entry.types.some((type) => proves(env, type, wanted)),
  );
}

function provesBindingField(env: Env, proof: Proof, target: Type, field: TsSymbol): boolean {
  const { Null, Undefined } = env.native.sync.TypeFlags;
  const wanted = env.native.checker.getTypeOfSymbol(field);
  const annotated = proof.annotatedFields?.get(field.name);
  let hasObject = false;
  for (const member of unionMembers(proof.type)) {
    if ((member.flags & (Null | Undefined)) !== 0) {
      if (!cachedIsAssignable(env.native, env.cache, member, target)) return false;
      continue;
    }
    if (!provesBindingMemberField(env, member, field, wanted, proof.caughtFields, annotated)) return false;
    hasObject = true;
  }
  return hasObject;
}

function provesBindingMemberField(
  env: Env,
  member: Type,
  field: TsSymbol,
  wanted: Type,
  caughtFields: ReadonlySet<string> | undefined,
  annotated: Type | undefined,
): boolean {
  if (caughtFields?.has(field.name) === true) return false;
  if (provesField(env, member, field, undefined, caughtFields)) return true;
  const own = member.getProperty(field.name);
  if (own === undefined) return false;
  const given = annotated ?? env.native.checker.getTypeOfSymbol(own);
  if (annotated !== undefined && proves(env, given, wanted)) return true;
  return provesRefinedValue(env, given, wanted);
}

function provesRefinedValue(env: Env, given: Type, wanted: Type): boolean {
  const { Any, Unknown, Never } = env.native.sync.TypeFlags;
  if ((given.flags & (Any | Unknown | Never)) !== 0) return false;
  const wantedMembers = unionMembers(wanted);
  if (!wantedMembers.some((member) => leafKind(env.native, member) === "refined")) return false;
  return unionMembers(given).every((givenMember) => wantedMembers.some((wantedMember) =>
    proves(env, givenMember, wantedMember) || provesRefinedLeaf(env, givenMember, wantedMember),
  ));
}

function provesRefinedLeaf(env: Env, given: Type, wanted: Type): boolean {
  const { sync } = env.native;
  const flags = sync.TypeFlags;
  if ((wanted.flags & flags.TemplateLiteral) !== 0) {
    return (given.flags & (flags.String | flags.StringLiteral | flags.TemplateLiteral)) !== 0;
  }
  if (!wanted.isIntersectionType()) return false;
  const scalar = flags.StringLike | flags.NumberLike | flags.BigIntLike | flags.BooleanLike | flags.ESSymbolLike;
  const base = wanted.getTypes().find((part) => (part.flags & scalar) !== 0);
  return base !== undefined && proves(env, given, base);
}

function optionalDataFieldSound(env: Env, field: TsSymbol, target: Type, proofs: readonly Proof[]): boolean {
  const claiming = proofs.filter((proof) => unionMembers(proof.type).some((member) => member.getProperty(field.name) !== undefined));
  if (claiming.length === 0) return true;
  return claiming.some((proof) => provesBindingField(env, proof, target, field));
}

function provesInlinePrimitive({ sync }: NativeTypes, kind: string | undefined, target: Type): boolean {
  if (kind === undefined) return false;
  const { String: StringFlag, Number: NumberFlag, Boolean: BooleanFlag, BooleanLiteral, BigInt: BigIntFlag, ESSymbol, TemplateLiteral } = sync.TypeFlags;
  if (kind === "boolean") {
    if ((target.flags & BooleanFlag) !== 0) return true;
    return unionMembers(target).filter((member) => (member.flags & BooleanLiteral) !== 0).length === 2;
  }
  const flag = kind === "string" ? (StringFlag | TemplateLiteral)
    : kind === "number" ? NumberFlag
      : kind === "bigint" ? BigIntFlag
        : kind === "symbol" ? ESSymbol
          : 0;
  return flag !== 0 && unionMembers(target).some((member) =>
    (member.flags & flag) !== 0 || (member.isIntersectionType() && member.getTypes().some((part) => (part.flags & flag) !== 0)),
  );
}

function provesInlineExpr(env: Env, raw: Node, wanted: Type): boolean {
  const node = unwrapExpression(raw);
  const { checker, sync, ...native } = env.native;
  if (node.type === "Literal" && node.value === null) {
    return unionMembers(wanted).some((member) => (member.flags & sync.TypeFlags.Null) !== 0);
  }
  if (isGlobalIdentifier(node, "undefined", env.source)) {
    return unionMembers(wanted).some((member) => (member.flags & sync.TypeFlags.Undefined) !== 0);
  }
  const tsNode = native.node(node);
  const exprType = tsNode === undefined ? undefined : checker.getTypeAtLocation(tsNode);
  if (exprType === undefined || (exprType.flags & (sync.TypeFlags.Any | sync.TypeFlags.Unknown)) !== 0 ||
    !unionMembers(exprType).every((member) => leafKind(env.native, member) !== undefined)) {
    return false;
  }
  return proves(env, exprType, wanted);
}

type UnionVariant =
  | { readonly kind: "callable"; readonly type: Type }
  | { readonly kind: "binding"; readonly type: Type; readonly spec: BindingSpec }
  | { readonly kind: "plain"; readonly type: Type };

function mixedUnionGap(env: Env, target: Type, check: Check, proofs: readonly Proof[]): Finding | undefined {
  const { Null, Undefined } = env.native.sync.TypeFlags;
  const nonNull = unionMembers(target).filter((member) => (member.flags & (Null | Undefined)) === 0);
  if (nonNull.length < 2) return undefined;
  const variants = classifyUnionVariants(env.native, nonNull);
  if (variants === undefined) return undefined;
  if (!nullabilityOk(env.native, target, check)) return { messageId: "unprovenUnion", fields: "" };
  const branches = check.branches !== undefined && check.branches.length > 0 ? check.branches : [check];
  for (const branch of branches) {
    const branchProofs = branch === check ? proofs : proofsOf(env, branch);
    if (branchProofs === undefined) return undefined;
    if (!branchProvesUnion(env, target, variants, branch, branchProofs)) return { messageId: "unprovenUnion", fields: "" };
  }
  return undefined;
}

function branchProvesUnion(
  env: Env,
  target: Type,
  variants: readonly UnionVariant[],
  branch: Check,
  branchProofs: readonly Proof[],
): boolean {
  return branchProofs.some((proof) => unionProofProvesVariants(env, target, variants, proof)) ||
    variants.some((variant) => branchProvesVariant(env, target, variant, branch, branchProofs)) ||
    plainVariantsProvenInline(env, variants, branch);
}

function unionProofProvesVariants(env: Env, target: Type, variants: readonly UnionVariant[], proof: Proof): boolean {
  const { Null, Undefined } = env.native.sync.TypeFlags;
  const members = unionMembers(proof.type);
  if (members.length === 0) return false;
  return members.every((member) => {
    if ((member.flags & (Null | Undefined)) !== 0) return cachedIsAssignable(env.native, env.cache, member, target);
    const singleProof: Proof = { type: member, caughtFields: proof.caughtFields, annotatedFields: proof.annotatedFields };
    return variants.some((variant) => singleProofProvesVariant(env, target, variant, singleProof));
  });
}

function singleProofProvesVariant(env: Env, target: Type, variant: UnionVariant, proof: Proof): boolean {
  switch (variant.kind) {
    case "callable":
      return singleBranchCallableGap(env, variant.type, UNCHECKED, [proof]) === undefined;
    case "binding":
      return bindingSpecsGap(env, target, [variant.spec], UNCHECKED, [proof], false) === undefined;
    case "plain":
      return provesProof(env, proof, variant.type);
  }
}

function plainVariantsProvenInline(env: Env, variants: readonly UnionVariant[], branch: Check): boolean {
  const plainTypes = variants.filter((variant) => variant.kind === "plain").map((variant) => variant.type);
  if (plainTypes.length === 0) return false;
  if (branch.inline.paramPrimitive === "boolean") {
    const hasTrue = plainTypes.some((type) => (type.flags & env.native.sync.TypeFlags.Boolean) !== 0 || (type.isBooleanLiteralType() && type.value === true));
    const hasFalse = plainTypes.some((type) => (type.flags & env.native.sync.TypeFlags.Boolean) !== 0 || (type.isBooleanLiteralType() && type.value === false));
    if (hasTrue && hasFalse) return true;
  }
  return plainTypes.some((type) =>
    provesInlinePrimitive(env.native, branch.inline.paramPrimitive, type) ||
    branch.inline.paramLiteralNodes.some((expr) => provesInlineExpr(env, expr, type)),
  );
}

function classifyUnionVariants(native: NativeTypes, members: readonly Type[]): readonly UnionVariant[] | undefined {
  const variants: UnionVariant[] = [];
  let hasCallableOrBinding = false;
  for (const member of members) {
    if (isCallableType(native, member)) {
      hasCallableOrBinding = true;
      variants.push({ kind: "callable", type: member });
      continue;
    }
    const spec = bindingSpec(native, member);
    if (spec !== undefined) {
      hasCallableOrBinding = true;
      variants.push({ kind: "binding", type: member, spec });
      continue;
    }
    if (leafKind(native, member) !== undefined || plainShape(native, member)?.claims === true) {
      variants.push({ kind: "plain", type: member });
      continue;
    }
    return undefined;
  }
  return hasCallableOrBinding ? variants : undefined;
}

function branchProvesVariant(
  env: Env,
  target: Type,
  variant: UnionVariant,
  branch: Check,
  branchProofs: readonly Proof[],
): boolean {
  switch (variant.kind) {
    case "callable":
      return singleBranchCallableGap(env, variant.type, branch, branchProofs) === undefined;
    case "binding":
      return bindingSpecsGap(env, target, [variant.spec], branch, branchProofs, false) === undefined;
    case "plain":
      return branchProofs.some((proof) => provesProof(env, proof, variant.type));
  }
}

function hasAnyInlineProof(check: Check): boolean {
  const { inline } = check;
  if (inline.callable || (inline.isObject && inline.isNonNull) || inline.paramPrimitive !== undefined ||
    inline.paramLiteralNodes.length > 0 || inline.methods.length > 0 || inline.primitives.length > 0 ||
    inline.literalExprs.length > 0 || inline.literalExprSets.length > 0 || inline.propertyChecks.length > 0 ||
    inline.instanceofTypes.length > 0) {
    return true;
  }
  return check.branches !== undefined && check.branches.some(hasAnyInlineProof);
}
