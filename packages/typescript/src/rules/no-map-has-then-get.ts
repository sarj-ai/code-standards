/**
 * @fileoverview no-map-has-then-get — read a collection entry once with get() instead of calling has() then get().
 */

import type { FixFn } from "@oxlint/plugins";
import type { Type } from "tsrs/sync";

import { defineRule, type ESTree, type Identifier, type Node, type SourceCode } from "../types.js";
import { collectReferencedIdentifiers, declarationBindsAny, forEachAstChild, isErasedExpression, isFunction, parentOf, patternBindsAny, unwrapExpression } from "../utils/ast.js";
import { nativeTypes, type NativeTypes, unionMembers } from "../utils/checked-native-source.js";
import { docsUrl } from "../utils/docs-url.js";
import { hasSideEffect } from "../utils/has-side-effect.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { runtimeExports } from "../utils/runtime-exports.js";
import { getPropertyName } from "../utils/static-string.js";
import { type TsrsServices, tsrsServices } from "../utils/tsrs-services.js";

const NAME = "no-map-has-then-get";
const MAX_SOURCE_LENGTH = 200_000;
const COLLECTION_NAMES: ReadonlySet<string> = new Set([
  "Map",
  "ReadonlyMap",
  "WeakMap",
  "URLSearchParams",
  "ReadonlyURLSearchParams",
  "Headers",
  "FormData",
]);
const MAP_NAMES: ReadonlySet<string> = new Set(["Map", "ReadonlyMap", "WeakMap"]);
const MUTATING_METHODS: ReadonlySet<string> = new Set(["set", "delete", "clear", "append"]);

type ScanVerdict = "found" | "mutated" | "none";
type HasPolarity = "positive" | "negated";

interface CollectionVerdict {
  readonly matched: boolean;
  readonly autofixable: boolean;
}

const UNMATCHED_VERDICT: CollectionVerdict = { matched: false, autofixable: false };

interface HasCall {
  readonly call: ESTree.CallExpression;
  readonly receiver: Node;
  readonly key: Node;
  readonly optional: boolean;
}

interface Candidate {
  readonly hasCall: HasCall;
  readonly receiverText: string;
  readonly fix: FixFn | null;
}

export default defineRule({
  meta: {
    type: "suggestion",
    fixable: "code",
    docs: {
      description: "Read a collection entry once with get() and check the result instead of calling has() then get().",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      noMapHasThenGet:
        "Calling `{{receiver}}.has(...)` before `{{receiver}}.get(...)` repeats the lookup and discards the value witness. Read once with `const value = {{receiver}}.get(...)` and check whether it is present.",
    },
  },
  createOnce(context) {
    let tsrs: TsrsServices | null = null;
    let candidates: Candidate[] = [];
    let reported = new Set<Node>();

    function record(hasCall: HasCall, fix: FixFn | null = null): void {
      if (reported.has(hasCall.call)) return;
      reported.add(hasCall.call);
      candidates.push({ hasCall, receiverText: context.sourceCode.getText(hasCall.receiver), fix });
    }

    function recordPositiveMatches(
      expr: Node,
      target: Node,
      source: SourceCode,
      fixFor: ((hasCall: HasCall) => FixFn | null) | null = null,
    ): void {
      for (const hasCall of positiveHasTerms(expr, source)) {
        if (!reported.has(hasCall.call) && containsMatchingGet(target, hasCall, source)) {
          record(hasCall, fixFor === null ? null : fixFor(hasCall));
        }
      }
    }

    function recordNegatedMatches(
      expr: Node,
      matches: (hasCall: HasCall) => boolean,
      source: SourceCode,
      fixFor: ((hasCall: HasCall) => FixFn | null) | null = null,
    ): void {
      for (const negated of negatedHasTerms(expr, source)) {
        if (!reported.has(negated.call) && matches(negated)) {
          record(negated, fixFor === null ? null : fixFor(negated));
        }
      }
    }

    function checkIfStatement(node: ESTree.IfStatement): void {
      const source = context.sourceCode;
      recordPositiveMatches(node.test, node.consequent, source, (hasCall) =>
        buildIfReturnFix(node, hasCall, "positive", source),
      );
      const alternate = node.alternate;
      if (alternate !== null) {
        recordNegatedMatches(
          node.test,
          (negated) => containsMatchingGet(alternate, negated, source),
          source,
          (negated) => buildIfReturnFix(node, negated, "negated", source),
        );
        return;
      }
      const following = followingStatements(node);
      if (following.length === 0) return;
      if (alwaysExits(node.consequent)) {
        recordNegatedMatches(
          node.test,
          (negated) => statementsContainMatchingGet(following, negated, source),
          source,
          (negated) => buildIfReturnFix(node, negated, "negated", source),
        );
        return;
      }
      const negated = negatedHasCall(node.test, source);
      if (
        negated !== null &&
        !negated.optional &&
        !reported.has(negated.call) &&
        isOnlySetOnSameKey(node.consequent, negated, source) &&
        statementsContainMatchingGet(following, negated, source)
      ) {
        record(negated);
      }
    }

    function checkLogicalExpression(node: ESTree.LogicalExpression): void {
      const source = context.sourceCode;
      if (node.operator === "&&") {
        recordPositiveMatches(node.left, node.right, source);
      } else if (node.operator === "||") {
        recordNegatedMatches(node.left, (negated) => containsMatchingGet(node.right, negated, source), source);
      }
    }

    function checkConditionalExpression(node: ESTree.ConditionalExpression): void {
      const source = context.sourceCode;
      recordPositiveMatches(node.test, node.consequent, source, (hasCall) =>
        buildConditionalFix(node, hasCall, "positive", source),
      );
      recordNegatedMatches(
        node.test,
        (negated) => containsMatchingGet(node.alternate, negated, source),
        source,
        (negated) => buildConditionalFix(node, negated, "negated", source),
      );
    }

    return {
      before() {
        tsrs = null;
        candidates = [];
        reported = new Set<Node>();
        const source = context.sourceCode;
        const file = { filename: context.filename, cwd: context.cwd };
        if (
          source.text.length > MAX_SOURCE_LENGTH ||
          !source.text.includes(".has(") ||
          !source.text.includes(".get(") ||
          isTestFile(file) ||
          isGeneratedFile(file, source.text)
        ) {
          return false;
        }
        tsrs = tsrsServices(context);
        return tsrs !== null;
      },
      IfStatement: checkIfStatement,
      LogicalExpression: checkLogicalExpression,
      ConditionalExpression: checkConditionalExpression,
      "Program:exit"() {
        try {
          if (tsrs === null || candidates.length === 0) return;
          const verdicts = tsrs.run((file) => {
            const native = nativeTypes(file);
            const types = native.file.typesOf(candidates.map((item) => item.hasCall.receiver)) as (Type | undefined)[];
            const typeVerdicts = new Map<Type, CollectionVerdict>();
            return candidates.map((candidate, index) => {
              const type = types[index];
              if (type === undefined) return UNMATCHED_VERDICT;
              let verdict = typeVerdicts.get(type);
              if (verdict === undefined) {
                verdict = inspectCollectionType(native, type);
                typeVerdicts.set(type, verdict);
              }
              const { receiver, key } = candidate.hasCall;
              if (verdict.autofixable && candidate.fix !== null &&
                  mayInvokeOperatorHook(native, context.sourceCode, [receiver, key])) {
                return { ...verdict, autofixable: false };
              }
              return verdict;
            });
          });
          if (verdicts === null) return;
          for (const [index, candidate] of candidates.entries()) {
            const verdict = verdicts[index];
            if (verdict?.matched !== true) continue;
            const fix = verdict.autofixable ? candidate.fix : null;
            context.report({
              node: candidate.hasCall.call,
              messageId: "noMapHasThenGet",
              data: { receiver: candidate.receiverText },
              ...(fix !== null && { fix }),
            });
          }
        } finally {
          candidates = [];
          reported = new Set<Node>();
        }
      },
    };
  },
});

function inspectCollectionType(native: NativeTypes, type: Type | undefined): CollectionVerdict {
  if (type === undefined) return UNMATCHED_VERDICT;
  const flags = native.sync.TypeFlags;
  const nonNullable = type.getNonNullableType();
  if ((nonNullable.flags & (flags.Any | flags.Unknown | flags.Never | flags.TypeParameter | flags.Union | flags.Intersection)) !== 0) {
    return UNMATCHED_VERDICT;
  }
  const symbol = nonNullable.getSymbol();
  if (symbol === undefined || !COLLECTION_NAMES.has(symbol.name)) return UNMATCHED_VERDICT;
  if (!MAP_NAMES.has(symbol.name)) {
    const isBuiltIn =
      symbol.declarations.length > 0 &&
      symbol.declarations.every(
        (decl) =>
          native.program.getSourceFileMetadataByPath(decl.path)?.isDefaultLibrary === true ||
          decl.path.includes("/node_modules/") ||
          decl.path.includes("\\node_modules\\"),
      );
    return isBuiltIn ? { matched: true, autofixable: true } : UNMATCHED_VERDICT;
  }
  if (!native.file.isDefaultLibrarySymbol(symbol) || !nonNullable.isTypeReference()) return UNMATCHED_VERDICT;
  const valueType = native.checker.getTypeArguments(nonNullable)[1];
  if (valueType === undefined || typeAllowsUndefined(native, valueType)) return UNMATCHED_VERDICT;
  const options = native.program.getCompilerOptions();
  const strictNullChecks = options.strictNullChecks ?? options.strict === true;
  return {
    matched: true,
    autofixable: strictNullChecks && !typeAllowsNull(native, valueType),
  };
}

function typeAllowsNull(native: NativeTypes, type: Type, visiting: Set<Type> = new Set()): boolean {
  if (visiting.has(type)) return true;
  visiting.add(type);
  try {
    const flags = native.sync.TypeFlags;
    for (const member of unionMembers(type)) {
      if ((member.flags & (flags.Null | flags.Any | flags.Unknown)) !== 0) {
        return true;
      }
      if (member.isIntersectionType()) {
        const parts = member.getTypes();
        if (parts.length > 0 && parts.every((part) => typeAllowsNull(native, part, visiting))) {
          return true;
        }
        continue;
      }
      if ((member.flags & (flags.TypeParameter | flags.Conditional | flags.IndexedAccess | flags.Substitution)) !== 0) {
        const constraint = native.checker.getBaseConstraintOfType(member);
        if (constraint === undefined || typeAllowsNull(native, constraint, visiting)) {
          return true;
        }
      }
    }
    return false;
  } finally {
    visiting.delete(type);
  }
}

function typeAllowsUndefined(native: NativeTypes, type: Type, visiting: Set<Type> = new Set()): boolean {
  if (visiting.has(type)) return true;
  visiting.add(type);
  try {
    const flags = native.sync.TypeFlags;
    for (const member of unionMembers(type)) {
      if ((member.flags & (flags.Undefined | flags.Void | flags.Any | flags.Unknown)) !== 0) {
        return true;
      }
      if ((member.flags & (flags.TypeParameter | flags.Conditional | flags.IndexedAccess | flags.Substitution)) !== 0) {
        const constraint = native.checker.getBaseConstraintOfType(member);
        if (constraint === undefined || typeAllowsUndefined(native, constraint, visiting)) {
          return true;
        }
      }
    }
    return false;
  } finally {
    visiting.delete(type);
  }
}

function extractMethodCall(node: Node, method: string, source: SourceCode): HasCall | null {
  let expr = unwrapExpression(node);
  if (expr.type === "ChainExpression") expr = unwrapExpression(expr.expression);
  if (expr.type !== "CallExpression" || expr.optional) return null;
  const [arg, extra] = expr.arguments;
  if (arg === undefined || extra !== undefined || arg.type === "SpreadElement") return null;
  const callee = unwrapExpression(expr.callee);
  if (callee.type !== "MemberExpression" || getPropertyName(callee) !== method) return null;
  const receiver = unwrapExpression(callee.object);
  const key = unwrapExpression(arg);
  if (hasSideEffect(receiver, source) || hasSideEffect(key, source)) return null;
  return { call: expr, receiver, key, optional: callee.optional };
}

function positiveHasTerms(node: Node, source: SourceCode): HasCall[] {
  const unwrapped = unwrapExpression(node);
  if (unwrapped.type === "LogicalExpression" && unwrapped.operator === "&&") {
    return [...positiveHasTerms(unwrapped.left, source), ...positiveHasTerms(unwrapped.right, source)];
  }
  const hasCall = extractMethodCall(unwrapped, "has", source);
  return hasCall === null ? [] : [hasCall];
}

function negatedHasCall(node: Node, source: SourceCode): HasCall | null {
  const unwrapped = unwrapExpression(node);
  if (unwrapped.type !== "UnaryExpression" || unwrapped.operator !== "!") return null;
  return extractMethodCall(unwrapped.argument, "has", source);
}

function negatedHasTerms(node: Node, source: SourceCode): HasCall[] {
  const unwrapped = unwrapExpression(node);
  if (unwrapped.type === "LogicalExpression" && unwrapped.operator === "||") {
    return [...negatedHasTerms(unwrapped.left, source), ...negatedHasTerms(unwrapped.right, source)];
  }
  const hasCall = negatedHasCall(unwrapped, source);
  return hasCall === null ? [] : [hasCall];
}

function trackedIdentifierNames(hasCall: HasCall, source: SourceCode): Set<string> {
  const names = new Set<string>();
  collectReferencedIdentifiers(hasCall.receiver, source, names);
  collectReferencedIdentifiers(hasCall.key, source, names);
  return names;
}

function blockDeclaresAny(statements: readonly ESTree.Statement[], names: ReadonlySet<string>): boolean {
  return statements.some((statement) => declarationBindsAny(statement, names));
}

function statementsContainMatchingGet(statements: readonly ESTree.Statement[], hasCall: HasCall, source: SourceCode): boolean {
  const trackedNames = trackedIdentifierNames(hasCall, source);
  for (const statement of statements) {
    if (declarationBindsAny(statement, trackedNames)) return false;
    if (isGuardedSiblingKeyInit(statement, hasCall, source)) continue;
    const verdict = scanForMatchingGet(statement, hasCall, source, trackedNames);
    if (verdict === "found") return true;
    if (verdict === "mutated") return false;
  }
  return false;
}

function containsMatchingGet(root: Node, hasCall: HasCall, source: SourceCode): boolean {
  return scanForMatchingGet(root, hasCall, source, trackedIdentifierNames(hasCall, source)) === "found";
}

function isShadowedScope(node: Node, trackedNames: ReadonlySet<string>): boolean {
  if (node.type === "BlockStatement") return blockDeclaresAny(node.body, trackedNames);
  if (node.type === "ForStatement") {
    return node.init?.type === "VariableDeclaration" && declarationBindsAny(node.init, trackedNames);
  }
  if (node.type === "CatchClause") return patternBindsAny(node.param, trackedNames);
  return false;
}

function inspectCallForVerdict(node: ESTree.CallExpression, hasCall: HasCall, source: SourceCode): ScanVerdict {
  const getCall = extractMethodCall(node, "get", source);
  if (getCall !== null && sameExpression(getCall.receiver, hasCall.receiver) && sameExpression(getCall.key, hasCall.key)) {
    return "found";
  }
  return isCollectionMutation(node, hasCall.receiver) ? "mutated" : "none";
}

function scanForMatchingGet(
  root: Node,
  hasCall: HasCall,
  source: SourceCode,
  trackedNames: ReadonlySet<string>,
): ScanVerdict {
  let result: ScanVerdict = "none";

  function visitForInOrOf(node: ESTree.ForInStatement | ESTree.ForOfStatement): boolean {
    if (node.left.type === "VariableDeclaration") {
      return declarationBindsAny(node.left, trackedNames)
        ? visit(node.right)
        : forEachAstChild(node, source.visitorKeys, visit);
    }
    if (writesExpression(node.left, hasCall.receiver) || writesExpression(node.left, hasCall.key)) {
      if (visit(node.right)) return true;
      result = "mutated";
      return true;
    }
    return forEachAstChild(node, source.visitorKeys, visit);
  }

  function visit(node: Node): boolean {
    if (result !== "none") return true;
    if (isFunction(node) || isShadowedScope(node, trackedNames)) return false;

    if (node.type === "ForInStatement" || node.type === "ForOfStatement") {
      return visitForInOrOf(node);
    }

    if (node.type === "CallExpression") {
      const callVerdict = inspectCallForVerdict(node, hasCall, source);
      if (callVerdict !== "none") {
        result = callVerdict;
        return true;
      }
    }

    if (isWriteToHasCall(node, hasCall)) {
      result = "mutated";
      return true;
    }

    return forEachAstChild(node, source.visitorKeys, visit);
  }

  visit(root);
  return result;
}

function isCollectionMutation(call: ESTree.CallExpression, receiver: Node): boolean {
  const callee = unwrapExpression(call.callee);
  if (callee.type !== "MemberExpression") return false;
  const name = getPropertyName(callee);
  return name !== null && MUTATING_METHODS.has(name) && sameExpression(unwrapExpression(callee.object), receiver);
}

function writesExpression(target: Node, expr: Node): boolean {
  const unwrappedTarget = unwrapExpression(target);
  switch (unwrappedTarget.type) {
    case "ObjectPattern":
      return unwrappedTarget.properties.some((prop) =>
        prop.type === "RestElement"
          ? writesExpression(prop.argument, expr)
          : writesExpression(prop.value, expr),
      );
    case "ArrayPattern":
      return unwrappedTarget.elements.some((element) => element !== null && writesExpression(element, expr));
    case "AssignmentPattern":
      return writesExpression(unwrappedTarget.left, expr);
    case "RestElement":
      return writesExpression(unwrappedTarget.argument, expr);
    default:
      break;
  }
  const unwrappedExpr = unwrapExpression(expr);
  if (sameExpression(unwrappedTarget, unwrappedExpr)) return true;
  switch (unwrappedExpr.type) {
    case "ChainExpression":
      return writesExpression(unwrappedTarget, unwrappedExpr.expression);
    case "MemberExpression":
      return (
        writesExpression(unwrappedTarget, unwrappedExpr.object) ||
        (unwrappedExpr.computed && writesExpression(unwrappedTarget, unwrappedExpr.property))
      );
    case "TemplateLiteral":
      return unwrappedExpr.expressions.some((item) => writesExpression(unwrappedTarget, item));
    case "BinaryExpression":
      return writesExpression(unwrappedTarget, unwrappedExpr.left) || writesExpression(unwrappedTarget, unwrappedExpr.right);
    case "UnaryExpression":
      return writesExpression(unwrappedTarget, unwrappedExpr.argument);
    default:
      return false;
  }
}

function isGuardedSiblingKeyInit(
  statement: ESTree.Statement,
  hasCall: HasCall,
  source: SourceCode,
): boolean {
  if (statement.type !== "IfStatement" || statement.alternate !== null) return false;
  const sibling = negatedHasCall(statement.test, source);
  if (sibling === null || sibling.optional || !sameExpression(sibling.receiver, hasCall.receiver)) {
    return false;
  }
  return (
    isOnlySetOnSameKey(statement.consequent, sibling, source) &&
    !containsDisallowedMutation(statement.consequent, hasCall, sibling, source)
  );
}

function isOnlySetOnSameKey(consequent: ESTree.Statement, hasCall: HasCall, source: SourceCode): boolean {
  const statements = consequent.type === "BlockStatement" ? consequent.body : [consequent];
  if (
    statements.length === 0 ||
    (consequent.type === "BlockStatement" && blockDeclaresAny(statements, trackedIdentifierNames(hasCall, source)))
  ) {
    return false;
  }
  let sawMatchingSet = false;
  for (const statement of statements) {
    if (statement.type === "ExpressionStatement") {
      const expr = unwrapExpression(statement.expression);
      if (expr.type === "CallExpression" && isMatchingSetCall(expr, hasCall, source)) {
        sawMatchingSet = true;
        if (containsReceiverOrKeyWrite(expr, hasCall, source)) return false;
        continue;
      }
    }
    if (containsInitInvalidation(statement, hasCall, source)) return false;
  }
  return sawMatchingSet;
}

function isMatchingSetCall(call: ESTree.CallExpression, hasCall: HasCall, source: SourceCode): boolean {
  if (call.optional || call.arguments.length < 2) return false;
  const [firstArg] = call.arguments;
  if (firstArg === undefined || firstArg.type === "SpreadElement") return false;
  const callee = unwrapExpression(call.callee);
  if (callee.type !== "MemberExpression" || callee.optional || getPropertyName(callee) !== "set") return false;
  const receiver = unwrapExpression(callee.object);
  const key = unwrapExpression(firstArg);
  return !hasSideEffect(receiver, source) && sameExpression(receiver, hasCall.receiver) && sameExpression(key, hasCall.key);
}

function isWriteToHasCall(node: Node, hasCall: HasCall): boolean {
  return (
    (node.type === "AssignmentExpression" && (writesExpression(node.left, hasCall.receiver) || writesExpression(node.left, hasCall.key))) ||
    (node.type === "UpdateExpression" && (writesExpression(node.argument, hasCall.receiver) || writesExpression(node.argument, hasCall.key)))
  );
}

function containsReceiverOrKeyWrite(root: Node, hasCall: HasCall, source: SourceCode): boolean {
  let written = false;
  function visit(node: Node): boolean {
    if (written) return true;
    if (isFunction(node)) return false;
    if (isWriteToHasCall(node, hasCall)) {
      written = true;
      return true;
    }
    return forEachAstChild(node, source.visitorKeys, visit);
  }
  visit(root);
  return written;
}

function containsInitInvalidation(root: Node, hasCall: HasCall, source: SourceCode): boolean {
  let mutated = false;
  function visit(node: Node): boolean {
    if (mutated) return true;
    if (isFunction(node)) return false;
    if (isWriteToHasCall(node, hasCall)) {
      mutated = true;
      return true;
    }
    if (node.type === "CallExpression") {
      const callee = unwrapExpression(node.callee);
      if (callee.type === "MemberExpression") {
        const name = getPropertyName(callee);
        if ((name === "delete" || name === "clear") && sameExpression(unwrapExpression(callee.object), hasCall.receiver)) {
          mutated = true;
          return true;
        }
      }
    }
    return forEachAstChild(node, source.visitorKeys, visit);
  }
  visit(root);
  return mutated;
}

function containsDisallowedMutation(
  root: Node,
  hasCall: HasCall,
  allowedSet: HasCall,
  source: SourceCode,
): boolean {
  let mutated = false;
  function visit(node: Node): boolean {
    if (mutated) return true;
    if (isFunction(node)) return false;
    if (
      isWriteToHasCall(node, hasCall) ||
      (node.type === "CallExpression" && isCollectionMutation(node, hasCall.receiver) && !isMatchingSetCall(node, allowedSet, source))
    ) {
      mutated = true;
      return true;
    }
    return forEachAstChild(node, source.visitorKeys, visit);
  }
  visit(root);
  return mutated;
}

function alwaysExits(statement: ESTree.Statement): boolean {
  if (
    statement.type === "ReturnStatement" ||
    statement.type === "ThrowStatement" ||
    statement.type === "ContinueStatement" ||
    statement.type === "BreakStatement"
  ) {
    return true;
  }
  if (statement.type === "BlockStatement") {
    return statement.body.some((item) => alwaysExits(item));
  }
  if (statement.type === "IfStatement" && statement.alternate !== null) {
    return alwaysExits(statement.consequent) && alwaysExits(statement.alternate);
  }
  return false;
}

function followingStatements(node: ESTree.IfStatement): readonly ESTree.Statement[] {
  const parent = parentOf(node);
  if (parent === null) return [];
  const list =
    parent.type === "BlockStatement" || parent.type === "Program"
      ? parent.body
      : parent.type === "SwitchCase"
        ? parent.consequent
        : null;
  if (list === null) return [];
  const index = list.indexOf(node);
  return index === -1 ? [] : list.slice(index + 1);
}

function sameExpression(left: Node, right: Node): boolean {
  const a = unwrapExpression(left);
  const b = unwrapExpression(right);
  if (a.type !== b.type) return false;
  switch (a.type) {
    case "Identifier":
      return a.name === (b as Identifier).name;
    case "PrivateIdentifier":
      return a.name === (b as ESTree.PrivateIdentifier).name;
    case "ThisExpression":
      return true;
    case "Literal":
      return a.value === (b as Extract<Node, { type: "Literal" }>).value;
    case "MemberExpression": {
      const mb = b as ESTree.MemberExpression;
      return (
        a.computed === mb.computed &&
        a.optional === mb.optional &&
        sameExpression(a.object, mb.object) &&
        sameExpression(a.property, mb.property)
      );
    }
    case "TemplateLiteral": {
      const tb = b as ESTree.TemplateLiteral;
      return (
        a.quasis.length === tb.quasis.length &&
        a.expressions.length === tb.expressions.length &&
        a.quasis.every((q, i) => q.value.raw === tb.quasis[i]?.value.raw) &&
        a.expressions.every((expr, i) => {
          const other = tb.expressions[i];
          return other !== undefined && sameExpression(expr, other);
        })
      );
    }
    case "UnaryExpression": {
      const ub = b as ESTree.UnaryExpression;
      return a.operator === ub.operator && sameExpression(a.argument, ub.argument);
    }
    case "BinaryExpression": {
      const bb = b as ESTree.BinaryExpression;
      return a.operator === bb.operator && sameExpression(a.left, bb.left) && sameExpression(a.right, bb.right);
    }
    default:
      return false;
  }
}

function buildConditionalFix(
  node: ESTree.ConditionalExpression,
  hasCall: HasCall,
  polarity: HasPolarity,
  source: SourceCode,
): FixFn | null {
  if (!isDirectSingleHasTest(node.test, hasCall, polarity) || hasCommentInRange(source, node.range[0], node.range[1])) {
    return null;
  }
  const positiveBranch = polarity === "negated" ? node.alternate : node.consequent;
  const fallbackBranch = polarity === "negated" ? node.consequent : node.alternate;
  const getText = buildMatchingGetText(positiveBranch, hasCall, source);
  if (getText === null) return null;
  const coalesce = `${getText} ?? ${formatFallback(fallbackBranch, source)}`;
  const replacement = needsOuterParens(node, source) ? `(${coalesce})` : coalesce;
  return (fixer) => fixer.replaceText(node, replacement);
}

function needsOuterParens(node: ESTree.ConditionalExpression, source: SourceCode): boolean {
  if (isParenthesized(node, source)) return false;
  const parent = parentOf(node);
  if (parent === null) return false;
  switch (parent.type) {
    case "LogicalExpression":
      return parent.operator === "&&" || parent.operator === "||";
    case "BinaryExpression":
    case "UnaryExpression":
    case "AwaitExpression":
    case "UpdateExpression":
    case "TSAsExpression":
    case "TSSatisfiesExpression":
    case "TSNonNullExpression":
    case "TSTypeAssertion":
    case "TaggedTemplateExpression":
    case "ChainExpression":
      return true;
    case "MemberExpression":
      return parent.object === node;
    case "CallExpression":
    case "NewExpression":
      return parent.callee === node;
    case "ConditionalExpression":
      return parent.test === node;
    default:
      return false;
  }
}

function isParenthesized(node: Node, source: SourceCode): boolean {
  const before = source.getTokenBefore(node);
  const after = source.getTokenAfter(node);
  return (
    before !== null &&
    after !== null &&
    before.type === "Punctuator" &&
    before.value === "(" &&
    after.type === "Punctuator" &&
    after.value === ")"
  );
}

function buildIfReturnFix(
  node: ESTree.IfStatement,
  hasCall: HasCall,
  polarity: HasPolarity,
  source: SourceCode,
): FixFn | null {
  const parent = parentOf(node);
  if (
    parent === null ||
    (parent.type !== "BlockStatement" && parent.type !== "SwitchCase") ||
    !isDirectSingleHasTest(node.test, hasCall, polarity)
  ) {
    return null;
  }
  const consequentReturn = extractSingleReturn(node.consequent);
  const paired = consequentReturn === null ? null : resolvePairedReturn(node);
  if (consequentReturn === null || paired === null) return null;

  const positiveReturn = polarity === "negated" ? paired.secondReturn : consequentReturn;
  const fallbackReturn = polarity === "negated" ? consequentReturn : paired.secondReturn;
  if (positiveReturn.argument === null || fallbackReturn.argument === null) return null;

  const spanStart = node.range[0];
  if (hasCommentInRange(source, spanStart, paired.spanEnd)) return null;

  const getText = buildMatchingGetText(positiveReturn.argument, hasCall, source);
  if (getText === null) return null;

  const fallbackText = formatFallback(fallbackReturn.argument, source);
  const semicolon =
    source.text[paired.secondReturn.range[1] - 1] === ";" || source.text[consequentReturn.range[1] - 1] === ";"
      ? ";"
      : "";
  const replacement = `return ${getText} ?? ${fallbackText}${semicolon}`;
  return (fixer) => fixer.replaceTextRange([spanStart, paired.spanEnd], replacement);
}

function resolvePairedReturn(
  node: ESTree.IfStatement,
): { readonly secondReturn: ESTree.ReturnStatement; readonly spanEnd: number } | null {
  if (node.alternate !== null) {
    const secondReturn = extractSingleReturn(node.alternate);
    return secondReturn === null ? null : { secondReturn, spanEnd: node.range[1] };
  }
  const [next] = followingStatements(node);
  return next?.type === "ReturnStatement" ? { secondReturn: next, spanEnd: next.range[1] } : null;
}

function extractSingleReturn(statement: ESTree.Statement): ESTree.ReturnStatement | null {
  if (statement.type === "ReturnStatement") return statement;
  if (statement.type === "BlockStatement" && statement.body.length === 1) {
    const [only] = statement.body;
    return only?.type === "ReturnStatement" ? only : null;
  }
  return null;
}

function isDirectSingleHasTest(test: Node, hasCall: HasCall, polarity: HasPolarity): boolean {
  if (polarity === "negated") {
    if (test.type !== "UnaryExpression" || test.operator !== "!") return false;
    const arg = test.argument;
    return arg === hasCall.call || (arg.type === "ChainExpression" && arg.expression === hasCall.call);
  }
  return test === hasCall.call || (test.type === "ChainExpression" && test.expression === hasCall.call);
}

function hasCommentInRange(source: SourceCode, start: number, end: number): boolean {
  return source.getAllComments().some((comment) => comment.range[0] < end && comment.range[1] > start);
}

function mayInvokeOperatorHook(native: NativeTypes, source: SourceCode, expressions: readonly Node[]): boolean {
  const operands: Node[] = [];
  function visit(expression: Node): boolean {
    const node = unwrapExpression(expression);
    switch (node.type) {
      case "BinaryExpression":
        // A proxy or Symbol.hasInstance can run user code even without coercing either operand.
        if (node.operator === "in" || node.operator === "instanceof") return true;
        if (node.operator !== "===" && node.operator !== "!==") {
          markOperand(node.left);
          markOperand(node.right);
        }
        break;
      case "UnaryExpression":
        if (node.operator === "+" || node.operator === "-" || node.operator === "~") {
          markOperand(node.argument);
        }
        break;
      case "TemplateLiteral":
        for (const operand of node.expressions) markOperand(operand);
        break;
    }
    return forEachAstChild(node, source.visitorKeys, visit);
  }
  function markOperand(expression: Node): void {
    // Read through assertions so a cast to a primitive cannot hide an object.
    const operand = unwrapExpression(expression);
    switch (operand.type) {
      case "Literal":
        if ("regex" in operand) operands.push(operand);
        break;
      case "BinaryExpression":
      case "UnaryExpression":
      case "TemplateLiteral":
        // These produce primitives. The recursive walk checks their own operands.
        break;
      default:
        operands.push(operand);
    }
  }
  if (expressions.some(visit)) return true;
  if (operands.length === 0) return false;
  // A sloppy function can box a primitive `this`, including when a typed alias is used here.
  if (!hasStrictEvaluation(source)) return true;
  const types = native.file.typesOf(operands) as (Type | undefined)[];
  return types.some((type) => type === undefined || !isPrimitiveOperandType(native, type));
}

function hasStrictEvaluation(source: SourceCode): boolean {
  const program = source.ast;
  return program.body.some((statement) => {
    switch (statement.type) {
      case "ExpressionStatement":
        return statement.directive === "use strict";
      case "ImportDeclaration":
        return statement.importKind !== "type" && (statement.specifiers.length === 0 ||
          statement.specifiers.some((specifier) => specifier.type !== "ImportSpecifier" || specifier.importKind !== "type"));
      case "ExportAllDeclaration":
        return statement.exportKind !== "type";
      case "ExportNamedDeclaration":
        return statement.exportKind !== "type" && statement.declaration === null && statement.specifiers.length === 0;
      default:
        return false;
    }
  }) || runtimeExports(program).exports.length > 0;
}

function isPrimitiveOperandType(native: NativeTypes, type: Type): boolean {
  const flags = native.sync.TypeFlags;
  const primitive = flags.StringLike | flags.NumberLike | flags.BooleanLike | flags.BigIntLike |
    flags.ESSymbolLike | flags.Null | flags.Undefined;
  const constrained = (type.flags & flags.TypeParameter) === 0 ? type : native.checker.getBaseConstraintOfType(type);
  return constrained !== undefined && unionMembers(constrained).every((member) => {
    const parts = member.isIntersectionType() ? member.getTypes() : [member];
    return parts.some((part) => (part.flags & primitive) !== 0);
  });
}

function buildMatchingGetText(node: Node, hasCall: HasCall, source: SourceCode): string | null {
  const call = unwrapNonNullGetCall(node);
  if (call === null || call.optional) return null;
  const [arg, extra] = call.arguments;
  if (arg === undefined || extra !== undefined || arg.type === "SpreadElement") return null;
  const callee = call.callee;
  if (callee.type !== "MemberExpression" || getPropertyName(callee) !== "get") return null;
  const receiver = unwrapExpression(callee.object);
  const key = unwrapExpression(arg);
  // The replacement evaluates each expression once. A property read can invoke a getter each time.
  const sideEffectOptions = { considerGetters: true };
  if (
    hasSideEffect(receiver, source, sideEffectOptions) ||
    hasSideEffect(key, source, sideEffectOptions) ||
    !sameExpression(receiver, hasCall.receiver) ||
    !sameExpression(key, hasCall.key)
  ) {
    return null;
  }
  if (!hasCall.optional) {
    return callee.optional ? null : source.getText(call);
  }
  return callee.optional ? source.getText(call) : insertOptionalChainIntoGetCall(call, callee, source);
}

function unwrapNonNullGetCall(node: Node): ESTree.CallExpression | null {
  if (node.type === "ChainExpression") {
    const inner = node.expression;
    return inner.type === "TSNonNullExpression" && inner.expression.type === "CallExpression"
      ? inner.expression
      : null;
  }
  if (node.type !== "TSNonNullExpression") return null;
  const inner = node.expression;
  if (inner.type === "CallExpression") return inner;
  return inner.type === "ChainExpression" && inner.expression.type === "CallExpression"
    ? inner.expression
    : null;
}

function insertOptionalChainIntoGetCall(
  call: ESTree.CallExpression,
  callee: ESTree.MemberExpression,
  source: SourceCode,
): string | null {
  if (isErasedExpression(callee.object)) return null;
  const token = callee.computed
    ? source.getTokenBefore(callee.property, (item) => item.value === "[")
    : source.getTokenBefore(callee.property);
  const expected = callee.computed ? "[" : ".";
  if (token === null || token.value !== expected || token.range[0] < call.range[0] || token.range[1] > call.range[1]) {
    return null;
  }
  const callText = source.getText(call);
  const relStart = token.range[0] - call.range[0];
  const relEnd = token.range[1] - call.range[0];
  const replacement = callee.computed ? "?.[" : "?.";
  return `${callText.slice(0, relStart)}${replacement}${callText.slice(relEnd)}`;
}

function formatFallback(fallback: Node, source: SourceCode): string {
  const text = source.getText(fallback);
  return needsFallbackParens(fallback) ? `(${text})` : text;
}

function needsFallbackParens(node: Node): boolean {
  switch (node.type) {
    case "LogicalExpression":
      return node.operator === "&&" || node.operator === "||";
    case "ConditionalExpression":
    case "AssignmentExpression":
    case "YieldExpression":
    case "SequenceExpression":
    case "ArrowFunctionExpression":
      return true;
    default:
      return false;
  }
}
