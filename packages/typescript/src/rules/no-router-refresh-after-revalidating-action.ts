/**
 * @fileoverview no-router-refresh-after-revalidating-action — a Server Action that revalidates already returns the
 * re-rendered route, so a following `router.refresh()` requests and renders it a second time.
 */

import { defineRule, type ESTree, type Identifier, type Node, type SourceCode, type TsVariable } from "../types.js";
import {
  forEachOwnAstChild,
  isWrittenOrDeleted,
  outerExpression,
  parentOf,
  unconditionallyTerminates,
  unwrapExpression,
} from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { importSpecifierName } from "../utils/import-specifier-name.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { stableConstInitializer, stableValueBinding } from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName, staticPropertyName } from "../utils/static-string.js";
import { hasDirective, importBinding } from "./_import-binding.js";
import { relativeModulePath } from "./_relative-module.js";
import { fileFingerprint, parseModuleSource, readSmallRegularFile } from "./_shadcn-project.js";

const NAME = "no-router-refresh-after-revalidating-action";
const REVALIDATORS: ReadonlySet<string> = new Set(["revalidatePath", "revalidateTag", "updateTag"]);

type FunctionNode = ESTree.Function | ESTree.ArrowFunctionExpression;

interface ActionModule {
  /** Local names bound to `next/cache` value imports, mapped to their imported names. */
  readonly cacheFunctions: Map<string, string>;
  /** Local namespace aliases bound to `import * as ns from "next/cache"`. */
  readonly cacheNamespaces: Set<string>;
  /** Top-level function declarations and `const` function initializers by local name. */
  readonly functions: Map<string, FunctionNode>;
  /** Exported name to local name. */
  readonly exported: Map<string, string>;
}

interface UnvalidatedObjectShape {
  readonly keys: ReadonlySet<string>;
  readonly boolProps: ReadonlyMap<string, boolean>;
  readonly stringProps: ReadonlyMap<string, string>;
}

type ActionContract =
  | { readonly kind: "always" }
  | { readonly kind: "guarded"; readonly unvalidated: readonly UnvalidatedObjectShape[] };

interface CallerGuard {
  readonly negated: boolean;
  readonly test: Node;
}

interface RefreshedCall {
  readonly action: Identifier;
  readonly resultVariable: TsVariable | null;
  readonly guards: readonly CallerGuard[];
  readonly inBranch: boolean;
}

interface BlockSummary {
  readonly revalidated: boolean;
  readonly terminates: boolean;
  readonly sawRevalidatedReturn: boolean;
}

/** Per action module: the exported names whose normal (or guarded) returns follow an immediate revalidation. */
const actionModules = new Map<string, { readonly fingerprint: string; readonly contracts: ReadonlyMap<string, ActionContract> }>();
const stableRefreshMethods = new WeakMap<TsVariable, boolean>();

export default defineRule({
  meta: {
    type: "suggestion",
    docs: { description: "Do not call router.refresh() after awaiting a Server Action that revalidates on that path.", url: docsUrl(NAME) },
    schema: [],
    messages: {
      noRouterRefreshAfterRevalidatingAction:
        "The awaited Server Action always revalidates, so its response already re-renders this route; remove router.refresh().",
      noRouterRefreshAfterGuardedRevalidation:
        "The awaited Server Action already revalidated on this branch, so its response already re-renders this route; remove router.refresh().",
    },
  },
  createOnce(context) {
    let sourceCode: SourceCode;
    return {
      before() {
        sourceCode = context.sourceCode;
        const file = { filename: context.filename, cwd: context.cwd };
        const text = sourceCode.text;
        return text.includes("refresh") && text.includes("next/navigation") && !(isTestFile(file) || isGeneratedFile(file, text));
      },
      CallExpression(node) {
        const call = refreshedCall(node, sourceCode);
        if (call === null) return;
        const binding = importBinding(sourceCode, call.action);
        if (binding === null || binding.imported === "default" || binding.imported === "*") return;
        const path = relativeModulePath(context.filename, binding.source);
        if (path === null) return;
        const contract = actionContracts(path).get(binding.imported);
        if (contract === undefined) return;
        if (contract.kind === "always") {
          if (!call.inBranch) context.report({ node, messageId: "noRouterRefreshAfterRevalidatingAction" });
          return;
        }
        if (call.resultVariable !== null && guardsRuleOutAll(sourceCode, call.resultVariable, call.guards, contract.unvalidated)) {
          context.report({ node, messageId: "noRouterRefreshAfterGuardedRevalidation" });
        }
      },
    };
  },
});

interface ActionAnalysisContext {
  readonly module: ActionModule;
  readonly shadowed: ReadonlySet<string>;
  readonly helpers: ReadonlySet<string>;
  readonly unvalidated: UnvalidatedObjectShape[];
}

/** Locate the awaited action, its result binding (if any), and active guards preceding `router.refresh()`. */
function refreshedCall(node: ESTree.CallExpression, sourceCode: SourceCode): RefreshedCall | null {
  if (node.arguments.length > 0 || !isRouterRefreshCall(node, sourceCode)) return null;
  const statement = parentOf(node);
  if (statement?.type !== "ExpressionStatement") return null;

  const guards: CallerGuard[] = [];
  let cursor: ESTree.Statement = statement;
  let inBranch = false;

  while (true) {
    const parent = parentOf(cursor);
    if (parent === null) return null;
    if (parent.type === "BlockStatement") {
      const index = parent.body.indexOf(cursor);
      const found = scanPrecedingBlock(parent.body, index, guards, sourceCode);
      if (found === "blocked") return null;
      if (found !== null) return { action: found.action, resultVariable: found.resultVariable, guards, inBranch };
    }
    const enclosing = enclosingIfGuard(cursor, parent);
    if (enclosing === null) return null;
    guards.push(enclosing.guard);
    inBranch = true;
    cursor = enclosing.ifNode;
  }
}

function enclosingIfGuard(
  cursor: ESTree.Statement,
  parent: Node,
): { readonly ifNode: ESTree.IfStatement; readonly guard: CallerGuard } | null {
  let ifNode: Node | null = null;
  let branchNode: Node = cursor;
  if (parent.type === "IfStatement") {
    ifNode = parent;
  } else if (parent.type === "BlockStatement") {
    ifNode = parentOf(parent);
    branchNode = parent;
  }
  if (ifNode?.type !== "IfStatement" || contains(ifNode.test, isAwait)) return null;
  return { ifNode, guard: { negated: ifNode.alternate === branchNode, test: ifNode.test } };
}

interface AwaitedActionBinding {
  readonly action: Identifier;
  readonly resultVariable: TsVariable | null;
}

/**
 * Walk backwards in `statements` before `index`. Early-exit `if` statements without `await` contribute negated guards;
 * the first preceding `await` statement must be the awaited action call.
 */
function scanPrecedingBlock(
  statements: readonly ESTree.Statement[],
  index: number,
  guards: CallerGuard[],
  sourceCode: SourceCode,
): AwaitedActionBinding | "blocked" | null {
  for (let position = index - 1; position >= 0; position--) {
    const statement = statements[position];
    if (statement === undefined) continue;
    if (!contains(statement, isAwait)) {
      collectTerminatingBranchGuards(statement, guards);
      continue;
    }
    const binding = statement.type === "TryStatement"
      ? actionCompletingTry(statement, guards, sourceCode)
      : awaitedActionBinding(statement, sourceCode);
    return binding ?? "blocked";
  }
  return null;
}

function collectTerminatingBranchGuards(statement: ESTree.Statement, guards: CallerGuard[]): void {
  let branch: ESTree.Statement | null = statement;
  while (branch?.type === "IfStatement") {
    if (unconditionallyTerminates(branch.consequent)) {
      guards.push({ negated: true, test: branch.test });
      branch = branch.alternate;
    } else if (branch.alternate !== null && unconditionallyTerminates(branch.alternate)) {
      guards.push({ negated: false, test: branch.test });
      return;
    } else {
      return;
    }
  }
}

function isRouterRefreshCall(node: ESTree.CallExpression, sourceCode: SourceCode): boolean {
  const callee = unwrapExpression(node.callee);
  if (callee.type === "MemberExpression" && getPropertyName(callee) === "refresh") {
    const receiver = unwrapExpression(callee.object);
    return receiver.type === "Identifier" && isRouter(sourceCode, receiver);
  }
  return callee.type === "Identifier" && isDestructuredRouterRefresh(sourceCode, callee);
}

function isDestructuredRouterRefresh(sourceCode: SourceCode, identifier: Identifier): boolean {
  const variable = findVariable(sourceCode.getScope(identifier), identifier.name);
  const def = variable?.defs.length === 1 ? variable.defs[0] : undefined;
  if (variable === null || def === undefined || !stableValueBinding(variable) || def.node.type !== "VariableDeclarator" || def.node.id.type !== "ObjectPattern" || def.node.init === null) return false;
  const prop = parentOf(def.name);
  if (prop?.type !== "Property" || prop.value !== def.name) return false;
  const key = !prop.computed && prop.key.type === "Identifier"
    ? prop.key.name
    : prop.key.type === "Literal" && typeof prop.key.value === "string"
      ? prop.key.value
      : null;
  if (key !== "refresh") return false;
  const value = unwrapExpression(def.node.init);
  if (value.type !== "CallExpression" || value.arguments.length > 0) return false;
  const binding = importBinding(sourceCode, value.callee);
  return binding?.source === "next/navigation" && binding.imported === "useRouter";
}

function contains(node: Node, matches: (node: Node) => boolean): boolean {
  if (matches(node)) return true;
  if (node.type === "ArrowFunctionExpression" || node.type === "FunctionExpression" || node.type === "FunctionDeclaration") return false;
  return forEachOwnAstChild(node, (child) => contains(child, matches));
}

function isAwait(node: Node): boolean {
  return node.type === "AwaitExpression" || (node.type === "ForOfStatement" && node.await);
}

/** An action awaited at the end of a `try` block whose `catch` always leaves, so code after the `try` ran after it. */
function actionCompletingTry(
  statement: ESTree.TryStatement,
  guards: CallerGuard[],
  sourceCode: SourceCode,
): AwaitedActionBinding | null {
  const handlerBody = statement.handler?.body.body ?? [];
  const last = handlerBody.at(-1);
  if (statement.finalizer !== null || (last?.type !== "ReturnStatement" && last?.type !== "ThrowStatement") ||
    handlerBody.some((handled) => contains(handled, isAwait))) return null;
  const found = scanPrecedingBlock(statement.block.body, statement.block.body.length, guards, sourceCode);
  return found === "blocked" ? null : found;
}

/** The callee (and stable result variable, if assigned to one) of `await action(...)`. */
function awaitedActionBinding(statement: Node, sourceCode: SourceCode): AwaitedActionBinding | null {
  const extracted = extractAwaitedStatement(statement);
  if (extracted === null) return null;
  const awaited = unwrapExpression(extracted.expression);
  if (awaited.type !== "AwaitExpression") return null;
  const call = unwrapAwaitedActionCall(awaited.argument);
  if (call === null) return null;
  const callee = unwrapExpression(call.callee);
  if (callee.type !== "Identifier") return null;
  const resultVariable = extracted.resultIdentifier === null
    ? null
    : stableResultVariable(sourceCode, extracted.resultIdentifier);
  return { action: callee, resultVariable };
}

function extractAwaitedStatement(
  statement: Node,
): { readonly expression: Node; readonly resultIdentifier: Identifier | null } | null {
  if (statement.type === "ExpressionStatement") {
    const expression = unwrapExpression(statement.expression);
    if (expression.type !== "AssignmentExpression") return { expression, resultIdentifier: null };
    const { operator, left, right } = expression;
    if (operator === "&&=" || operator === "||=" || operator === "??=" || patternAwaits(left)) return null;
    return { expression: right, resultIdentifier: operator === "=" && left.type === "Identifier" ? left : null };
  }
  if (statement.type === "VariableDeclaration") {
    // Earlier declarators finish first, so only the last one can await the action that the refresh follows.
    const declarator = statement.declarations.at(-1);
    if (declarator === undefined || declarator.init === null || patternAwaits(declarator.id)) return null;
    return {
      expression: declarator.init,
      resultIdentifier: declarator.id.type === "Identifier" ? declarator.id : null,
    };
  }
  return null;
}

function unwrapAwaitedActionCall(argument: Node): ESTree.CallExpression | null {
  let call = unwrapExpression(argument);
  if (call.type === "CallExpression" && !call.optional && isVoidSyncFinallyCall(call)) {
    const calleeMember = unwrapExpression(call.callee);
    if (calleeMember.type === "MemberExpression") call = unwrapExpression(calleeMember.object);
  }
  return call.type === "CallExpression" && !call.optional ? call : null;
}

function stableResultVariable(sourceCode: SourceCode, resultIdentifier: Identifier): TsVariable | null {
  const variable = findVariable(sourceCode.getScope(resultIdentifier), resultIdentifier.name);
  return variable !== null && isNeverMutatedAfterInit(variable, resultIdentifier) ? variable : null;
}

function isVoidSyncFinallyCall(call: ESTree.CallExpression): boolean {
  const callee = unwrapExpression(call.callee);
  if (callee.type !== "MemberExpression" || callee.optional || getPropertyName(callee) !== "finally") return false;
  const [cb, extra] = call.arguments;
  if (cb === undefined || extra !== undefined || cb.type === "SpreadElement") return false;
  const fn = unwrapExpression(cb);
  if ((fn.type !== "ArrowFunctionExpression" && fn.type !== "FunctionExpression") || fn.async || fn.generator) return false;
  return fn.body?.type === "BlockStatement" && !contains(fn.body, (node) => node.type === "ReturnStatement");
}

/** Guards can prove the original result shape only while the object cannot escape or be modified. */
function isNeverMutatedAfterInit(variable: TsVariable, initId: Identifier): boolean {
  // Accept both declarations and a single assignment inside a try block.
  return variable.references.every((ref) => {
    if (ref.isWrite()) return ref.identifier === initId;
    const result = outerExpression(ref.identifier);
    const use = parentOf(result);
    if (use?.type === "BinaryExpression") return use.operator === "in" && use.right === result;
    if (use?.type !== "MemberExpression" || use.object !== result || isWrittenOrDeleted(use)) return false;
    // A method such as valueOf() can expose the object itself.
    const member = outerExpression(use);
    const parent = parentOf(member);
    return parent?.type !== "CallExpression" || parent.callee !== member;
  });
}

/** A destructuring default or computed key may await after the action's result is available. */
function patternAwaits(target: Node): boolean {
  return (target.type === "ObjectPattern" || target.type === "ArrayPattern") && contains(target, isAwait);
}

function isRouter(sourceCode: SourceCode, receiver: Identifier): boolean {
  const initializer = stableConstInitializer(sourceCode, receiver);
  if (initializer === null) return false;
  const value = unwrapExpression(initializer.value);
  if (value.type !== "CallExpression" || value.arguments.length > 0) return false;
  const binding = importBinding(sourceCode, value.callee);
  return binding?.source === "next/navigation" && binding.imported === "useRouter" &&
    hasStableRefreshMethod(sourceCode, initializer.variable);
}

function hasStableRefreshMethod(sourceCode: SourceCode, variable: TsVariable): boolean {
  const cached = stableRefreshMethods.get(variable);
  if (cached !== undefined) return cached;
  const stable = variable.references.every(({ identifier }) => {
    const receiver = outerExpression(identifier);
    const member = parentOf(receiver);
    if (member?.type !== "MemberExpression" || member.object !== receiver || !isWrittenOrDeleted(member)) return true;
    const key = staticPropertyName(member, sourceCode);
    return key !== null && key !== "refresh";
  });
  stableRefreshMethods.set(variable, stable);
  return stable;
}

function guardsRuleOutAll(
  sourceCode: SourceCode,
  resultVar: TsVariable,
  guards: readonly CallerGuard[],
  unvalidated: readonly UnvalidatedObjectShape[],
): boolean {
  return unvalidated.every((shape) => guards.some((guard) => guardRulesOutShape(sourceCode, resultVar, guard, shape)));
}

function guardRulesOutShape(
  sourceCode: SourceCode,
  resultVar: TsVariable,
  guard: CallerGuard,
  shape: UnvalidatedObjectShape,
): boolean {
  const expr = unwrapExpression(guard.test);
  if (expr.type === "UnaryExpression" && expr.operator === "!") {
    return guardRulesOutShape(sourceCode, resultVar, { negated: !guard.negated, test: expr.argument }, shape);
  }
  if (expr.type === "LogicalExpression") {
    return logicalGuardRulesOutShape(sourceCode, resultVar, guard.negated, expr, shape);
  }
  if (expr.type === "BinaryExpression") {
    return binaryGuardRulesOutShape(sourceCode, resultVar, guard.negated, expr, shape);
  }
  // `result.ok` (truthy check)
  const prop = resultProperty(sourceCode, resultVar, expr);
  if (prop === null) return false;
  const boolVal = shape.boolProps.get(prop);
  return boolVal !== undefined && (guard.negated ? boolVal : !boolVal);
}

function logicalGuardRulesOutShape(
  sourceCode: SourceCode,
  resultVar: TsVariable,
  negated: boolean,
  expr: ESTree.LogicalExpression,
  shape: UnvalidatedObjectShape,
): boolean {
  // Negated `A || B` gives `!A && !B`; positive `A && B` gives `A && B`.
  const decomposable = (negated && expr.operator === "||") || (!negated && expr.operator === "&&");
  if (!decomposable) return false;
  return guardRulesOutShape(sourceCode, resultVar, { negated, test: expr.left }, shape) ||
    guardRulesOutShape(sourceCode, resultVar, { negated, test: expr.right }, shape);
}

function binaryGuardRulesOutShape(
  sourceCode: SourceCode,
  resultVar: TsVariable,
  negated: boolean,
  expr: Extract<Node, { readonly type: "BinaryExpression" }>,
  shape: UnvalidatedObjectShape,
): boolean {
  if (expr.operator === "in") {
    const key = staticStringLiteral(expr.left);
    if (key === null || !isResultRef(sourceCode, resultVar, expr.right)) return false;
    // Flight drops undefined properties. A dynamic value cannot prove the key survived the round trip.
    if (negated) return shape.boolProps.has(key) || shape.stringProps.has(key);
    return !shape.keys.has(key) && !(key in Object.prototype);
  }
  if (expr.operator !== "===" && expr.operator !== "!==") return false;
  const eq = expr.operator === "===" ? !negated : negated;
  const compared = resultPropComparison(sourceCode, resultVar, expr.left, expr.right) ??
    resultPropComparison(sourceCode, resultVar, expr.right, expr.left);
  return compared !== null && comparisonRulesOutShape(compared, eq, shape);
}

function comparisonRulesOutShape(
  compared: { readonly prop: string; readonly value: boolean | string },
  eq: boolean,
  shape: UnvalidatedObjectShape,
): boolean {
  const actual = typeof compared.value === "string"
    ? shape.stringProps.get(compared.prop)
    : shape.boolProps.get(compared.prop);
  if (actual === undefined) return eq && !shape.keys.has(compared.prop);
  return eq ? actual !== compared.value : actual === compared.value;
}

function resultPropComparison(
  sourceCode: SourceCode,
  resultVar: TsVariable,
  propSide: Node,
  litSide: Node,
): { readonly prop: string; readonly value: boolean | string } | null {
  const prop = resultProperty(sourceCode, resultVar, propSide);
  if (prop === null) return null;
  const lit = unwrapExpression(litSide);
  if (lit.type === "Literal" && (typeof lit.value === "string" || typeof lit.value === "boolean")) {
    return { prop, value: lit.value };
  }
  return null;
}

function resultProperty(sourceCode: SourceCode, resultVar: TsVariable, node: Node): string | null {
  const target = unwrapExpression(node);
  if (target.type !== "MemberExpression" || !isResultRef(sourceCode, resultVar, target.object)) return null;
  return staticPropertyName(target, sourceCode);
}

function isResultRef(sourceCode: SourceCode, resultVar: TsVariable, node: Node): boolean {
  const target = unwrapExpression(node);
  return target.type === "Identifier" && findVariable(sourceCode.getScope(target), target.name) === resultVar;
}

function staticStringLiteral(node: Node): string | null {
  const target = unwrapExpression(node);
  return target.type === "Literal" && typeof target.value === "string" ? target.value : null;
}

function actionContracts(path: string): ReadonlyMap<string, ActionContract> {
  const fingerprint = fileFingerprint(path);
  const cached = actionModules.get(path);
  if (cached?.fingerprint === fingerprint) return cached.contracts;
  const contracts = new Map<string, ActionContract>();
  const module = readActionModule(path);
  if (module !== null) {
    const helpers = collectRevalidatingHelpers(module);
    for (const [name, local] of module.exported) {
      const action = module.functions.get(local);
      if (action === undefined) continue;
      const contract = analyzeAction(action, module, helpers);
      if (contract !== null) contracts.set(name, contract);
    }
  }
  actionModules.set(path, { fingerprint, contracts });
  return contracts;
}

function collectRevalidatingHelpers(module: ActionModule): ReadonlySet<string> {
  const helpers = new Set<string>();
  for (const [name, fn] of module.functions) {
    if (fn.async || fn.generator || fn.body?.type !== "BlockStatement") continue;
    const shadowed = declaredNames(fn);
    for (const statement of fn.body.body) {
      if (isDirectRevalidation(statement, module.cacheFunctions, module.cacheNamespaces, shadowed)) {
        helpers.add(name);
        break;
      }
      if (contains(statement, (node) => node.type === "ReturnStatement" || node.type === "ThrowStatement")) break;
    }
  }
  return helpers;
}

function analyzeAction(
  action: FunctionNode,
  module: ActionModule,
  helpers: ReadonlySet<string>,
): ActionContract | null {
  if (!action.async || action.generator || action.body?.type !== "BlockStatement") return null;
  const ctx: ActionAnalysisContext = { module, shadowed: declaredNames(action), helpers, unvalidated: [] };
  const summary = analyzeBlock(action.body.body, false, ctx);
  if (summary === null || (!summary.terminates && !summary.revalidated) || (!summary.revalidated && !summary.sawRevalidatedReturn)) return null;
  return ctx.unvalidated.length === 0 ? { kind: "always" } : { kind: "guarded", unvalidated: ctx.unvalidated };
}

function analyzeBlock(
  statements: readonly ESTree.Statement[],
  revalidatedIn: boolean,
  ctx: ActionAnalysisContext,
): BlockSummary | null {
  let revalidated = revalidatedIn;
  let sawRevalidatedReturn = false;

  for (const statement of statements) {
    if (isRevalidationStatement(statement, ctx.module, ctx.shadowed, ctx.helpers)) {
      revalidated = true;
      continue;
    }
    if (statement.type === "ThrowStatement") return { revalidated, terminates: true, sawRevalidatedReturn };
    if (statement.type === "ReturnStatement") {
      return analyzeReturnStatement({ statement, revalidated, sawRevalidatedReturn, ctx });
    }
    const branchSummary = analyzeBranchStatement(statement, revalidated, ctx);
    if (branchSummary === "invalid") return null;
    if (branchSummary !== null) {
      sawRevalidatedReturn ||= branchSummary.sawRevalidatedReturn;
      if (branchSummary.terminates) {
        return { revalidated: branchSummary.revalidated, terminates: true, sawRevalidatedReturn };
      }
      revalidated = branchSummary.revalidated;
      continue;
    }
    if (!revalidated && contains(statement, (node) => node.type === "ReturnStatement")) return null;
  }

  return { revalidated, terminates: false, sawRevalidatedReturn };
}

function analyzeReturnStatement(
  { statement, revalidated, sawRevalidatedReturn, ctx }: { statement: ESTree.ReturnStatement; revalidated: boolean; sawRevalidatedReturn: boolean; ctx: ActionAnalysisContext },
): BlockSummary | null {
  if (revalidated) return { revalidated: true, terminates: true, sawRevalidatedReturn: true };
  if (statement.argument === null) return null;
  const shape = classifyObjectReturn(statement.argument, ctx.module, ctx.shadowed);
  if (shape === null) return null;
  ctx.unvalidated.push(shape);
  return { revalidated: false, terminates: true, sawRevalidatedReturn };
}

function analyzeBranchStatement(
  statement: ESTree.Statement,
  revalidated: boolean,
  ctx: ActionAnalysisContext,
): BlockSummary | "invalid" | null {
  if (statement.type === "TryStatement") {
    // Let the enclosing block check for early returns without inferring anything from a finally clause.
    if (statement.finalizer !== null || statement.handler === null) return null;
    const tryRes = analyzeBlock(statement.block.body, revalidated, ctx);
    const catchRes = tryRes === null ? null : analyzeBlock(statement.handler.body.body, revalidated, ctx);
    return tryRes === null || catchRes === null ? "invalid" : mergeBranchSummaries(tryRes, catchRes);
  }
  if (statement.type === "IfStatement") {
    if (revalidated) return { revalidated: true, terminates: false, sawRevalidatedReturn: false };
    const consRes = analyzeStatement(statement.consequent, false, ctx);
    if (consRes === null) return "invalid";
    const altRes = statement.alternate === null
      ? { revalidated: false, terminates: false, sawRevalidatedReturn: false }
      : analyzeStatement(statement.alternate, false, ctx);
    return altRes === null ? "invalid" : mergeBranchSummaries(consRes, altRes);
  }
  return null;
}

function mergeBranchSummaries(first: BlockSummary, second: BlockSummary): BlockSummary {
  const sawRevalidatedReturn = first.sawRevalidatedReturn || second.sawRevalidatedReturn;
  if (first.terminates && second.terminates) {
    return { revalidated: first.revalidated && second.revalidated, terminates: true, sawRevalidatedReturn };
  }
  // Only paths that reach the next statement need to have revalidated.
  const revalidated = (first.terminates || first.revalidated) && (second.terminates || second.revalidated);
  return { revalidated, terminates: false, sawRevalidatedReturn };
}

function analyzeStatement(
  statement: ESTree.Statement,
  revalidatedIn: boolean,
  ctx: ActionAnalysisContext,
): BlockSummary | null {
  return analyzeBlock(
    statement.type === "BlockStatement" ? statement.body : [statement],
    revalidatedIn,
    ctx,
  );
}

function classifyObjectReturn(
  argument: ESTree.Expression,
  module: ActionModule,
  shadowed: ReadonlySet<string>,
): UnvalidatedObjectShape | null {
  const expr = unwrapExpression(argument);
  if (expr.type === "ObjectExpression") return classifyObjectLiteral(expr);
  if (expr.type === "CallExpression" && !expr.optional) {
    const callee = unwrapExpression(expr.callee);
    if (callee.type === "Identifier" && !shadowed.has(callee.name)) {
      const helper = module.functions.get(callee.name);
      const literal = helper === undefined ? null : singleObjectReturnExpression(helper);
      if (literal !== null) return classifyObjectLiteral(literal);
    }
  }
  return null;
}

function singleObjectReturnExpression(fn: FunctionNode): ESTree.ObjectExpression | null {
  if (fn.async || fn.generator || fn.body === null) return null;
  if (fn.body.type !== "BlockStatement") {
    const expr = unwrapExpression(fn.body);
    return expr.type === "ObjectExpression" ? expr : null;
  }
  const [only, extra] = fn.body.body;
  if (only === undefined || extra !== undefined || only.type !== "ReturnStatement" || only.argument === null) return null;
  const expr = unwrapExpression(only.argument);
  return expr.type === "ObjectExpression" ? expr : null;
}

function classifyObjectLiteral(expr: ESTree.ObjectExpression): UnvalidatedObjectShape | null {
  if (expr.properties.length === 0) return null;
  const keys = new Set<string>();
  const boolProps = new Map<string, boolean>();
  const stringProps = new Map<string, string>();
  for (const prop of expr.properties) {
    if (prop.type !== "Property" || prop.computed || prop.kind !== "init") return null;
    const key = prop.key.type === "Identifier" ? prop.key.name : staticStringLiteral(prop.key);
    if (key === null || key === "__proto__" || keys.has(key)) return null;
    keys.add(key);
    const val = unwrapExpression(prop.value);
    if (val.type === "Literal") {
      if (typeof val.value === "boolean") boolProps.set(key, val.value);
      else if (typeof val.value === "string") stringProps.set(key, val.value);
    }
  }
  return { keys, boolProps, stringProps };
}

function readActionModule(path: string): ActionModule | null {
  const source = readSmallRegularFile(path);
  if (source === null || !source.includes("use server") || !(source.includes("revalidate") || source.includes("updateTag"))) return null;
  const program = parseModuleSource({ path, source });
  if (program === null || !hasDirective(program, "use server")) return null;
  const module: ActionModule = { cacheFunctions: new Map(), cacheNamespaces: new Set(), functions: new Map(), exported: new Map() };
  for (const statement of program.body) {
    if (statement.type === "ImportDeclaration") readCacheImport(module, statement);
    else if (statement.type === "ExportNamedDeclaration") readExport(module, statement);
    else readDeclaration(module, statement, false);
  }
  return module.cacheFunctions.size === 0 && module.cacheNamespaces.size === 0 ? null : module;
}

function readCacheImport(module: ActionModule, statement: ESTree.ImportDeclaration): void {
  if (statement.source.value !== "next/cache" || statement.importKind === "type") return;
  for (const specifier of statement.specifiers) {
    if (specifier.type === "ImportSpecifier" && specifier.importKind !== "type") {
      module.cacheFunctions.set(specifier.local.name, importSpecifierName(specifier));
    } else if (specifier.type === "ImportNamespaceSpecifier") {
      module.cacheNamespaces.add(specifier.local.name);
    }
  }
}

function readExport(module: ActionModule, statement: ESTree.ExportNamedDeclaration): void {
  if (statement.declaration !== null) readDeclaration(module, statement.declaration, true);
  if (statement.source !== null || statement.exportKind === "type") return;
  for (const specifier of statement.specifiers) {
    if (specifier.exportKind !== "type" && specifier.exported.type === "Identifier" && specifier.local.type === "Identifier")
      module.exported.set(specifier.exported.name, specifier.local.name);
  }
}

function readDeclaration(module: ActionModule, declaration: Node, exported: boolean): void {
  if (declaration.type === "FunctionDeclaration" && declaration.id !== null) {
    module.functions.set(declaration.id.name, declaration);
    if (exported) module.exported.set(declaration.id.name, declaration.id.name);
    return;
  }
  if (declaration.type !== "VariableDeclaration" || declaration.kind !== "const") return;
  for (const { id, init } of declaration.declarations) {
    const value = init === null ? null : unwrapExpression(init);
    if (id.type !== "Identifier" || (value?.type !== "ArrowFunctionExpression" && value?.type !== "FunctionExpression")) continue;
    module.functions.set(id.name, value);
    if (exported) module.exported.set(id.name, id.name);
  }
}

/** Every identifier in the action's parameters or its own declarations, which may shadow a module import. */
function declaredNames(action: FunctionNode): ReadonlySet<string> {
  const names = new Set<string>();
  const collect = (pattern: Node) => contains(pattern, (node) => {
    if (node.type === "Identifier") names.add(node.name);
    return false;
  });
  for (const parameter of action.params) collect(parameter);
  if (action.body !== null) {
    contains(action.body, (node) => {
      if (node.type === "VariableDeclarator") collect(node.id);
      else if ((node.type === "FunctionDeclaration" || node.type === "ClassDeclaration") && node.id !== null) names.add(node.id.name);
      else if (node.type === "CatchClause" && node.param !== null) collect(node.param);
      return false;
    });
  }
  return names;
}

function isRevalidationStatement(
  statement: Node,
  module: ActionModule,
  shadowed: ReadonlySet<string>,
  helpers: ReadonlySet<string>,
): boolean {
  if (isDirectRevalidation(statement, module.cacheFunctions, module.cacheNamespaces, shadowed)) return true;
  if (statement.type !== "ExpressionStatement") return false;
  const call = unwrapExpression(statement.expression);
  if (call.type !== "CallExpression" || call.optional) return false;
  const callee = unwrapExpression(call.callee);
  return callee.type === "Identifier" && !shadowed.has(callee.name) && helpers.has(callee.name);
}

function isDirectRevalidation(
  statement: Node,
  cacheFunctions: ReadonlyMap<string, string>,
  cacheNamespaces: ReadonlySet<string>,
  shadowed: ReadonlySet<string>,
): boolean {
  if (statement.type !== "ExpressionStatement") return false;
  const call = unwrapExpression(statement.expression);
  if (call.type !== "CallExpression" || call.optional || call.arguments.some((argument) => argument.type === "SpreadElement")) return false;
  const imported = revalidatorName(call.callee, cacheFunctions, cacheNamespaces, shadowed);
  if (imported === undefined || !REVALIDATORS.has(imported)) return false;
  // A second `revalidateTag` argument is a stale-while-revalidate profile, which leaves the action response unrendered.
  return imported !== "revalidateTag" || call.arguments.length === 1;
}

function revalidatorName(
  calleeNode: Node,
  cacheFunctions: ReadonlyMap<string, string>,
  cacheNamespaces: ReadonlySet<string>,
  shadowed: ReadonlySet<string>,
): string | undefined {
  const callee = unwrapExpression(calleeNode);
  if (callee.type === "Identifier" && !shadowed.has(callee.name)) {
    return cacheFunctions.get(callee.name);
  }
  if (callee.type === "MemberExpression") {
    const object = unwrapExpression(callee.object);
    if (object.type === "Identifier" && !shadowed.has(object.name) && cacheNamespaces.has(object.name)) {
      return getPropertyName(callee) ?? undefined;
    }
  }
  return undefined;
}
