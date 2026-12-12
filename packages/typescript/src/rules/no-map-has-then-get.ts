/**
 * @fileoverview no-map-has-then-get — read a collection entry once with get() instead of calling has() then get().
 */

import type { Type } from "tsrs/sync";

import { defineRule, type ESTree, type Identifier, type Node, type SourceCode } from "../types.js";
import { forEachOwnAstChild, parentOf, unwrapExpression } from "../utils/ast.js";
import { nativeTypes, type NativeTypes, unionMembers } from "../utils/checked-native-source.js";
import { docsUrl } from "../utils/docs-url.js";
import { hasSideEffect } from "../utils/has-side-effect.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { getPropertyName } from "../utils/static-string.js";
import { type TsrsServices, tsrsServices } from "../utils/tsrs-services.js";

const NAME = "no-map-has-then-get";
const MAX_SOURCE_LENGTH = 200_000;
const COLLECTION_NAMES: ReadonlySet<string> = new Set([
  "Map",
  "ReadonlyMap",
  "URLSearchParams",
  "ReadonlyURLSearchParams",
  "Headers",
]);
const MAP_NAMES: ReadonlySet<string> = new Set(["Map", "ReadonlyMap"]);
const MUTATING_METHODS: ReadonlySet<string> = new Set(["set", "delete", "clear", "append"]);

type ScanVerdict = "found" | "mutated" | "none";

interface HasCall {
  readonly call: ESTree.CallExpression;
  readonly receiver: Node;
  readonly key: Node;
}

interface Candidate {
  readonly hasCall: HasCall;
  readonly receiverText: string;
}

export default defineRule({
  meta: {
    type: "suggestion",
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

    function record(hasCall: HasCall): void {
      if (reported.has(hasCall.call)) return;
      reported.add(hasCall.call);
      candidates.push({ hasCall, receiverText: context.sourceCode.getText(hasCall.receiver) });
    }

    function checkIfStatement(node: ESTree.IfStatement): void {
      const source = context.sourceCode;
      for (const hasCall of positiveHasTerms(node.test, source)) {
        if (containsMatchingGet(node.consequent, hasCall, source)) record(hasCall);
      }
      const negated = negatedHasCall(node.test, source);
      if (negated === null) return;
      if (node.alternate !== null) {
        if (containsMatchingGet(node.alternate, negated, source)) record(negated);
        return;
      }
      const following = followingStatements(node);
      if (
        following.length > 0 &&
        (alwaysExits(node.consequent) || isOnlySetOnSameKey(node.consequent, negated, source)) &&
        statementsContainMatchingGet(following, negated, source)
      ) {
        record(negated);
      }
    }

    function checkLogicalExpression(node: ESTree.LogicalExpression): void {
      const source = context.sourceCode;
      if (node.operator === "&&") {
        for (const hasCall of positiveHasTerms(node.left, source)) {
          if (containsMatchingGet(node.right, hasCall, source)) record(hasCall);
        }
      } else if (node.operator === "||") {
        const negated = negatedHasCall(node.left, source);
        if (negated !== null && containsMatchingGet(node.right, negated, source)) record(negated);
      }
    }

    function checkConditionalExpression(node: ESTree.ConditionalExpression): void {
      const source = context.sourceCode;
      for (const hasCall of positiveHasTerms(node.test, source)) {
        if (containsMatchingGet(node.consequent, hasCall, source)) record(hasCall);
      }
      const negated = negatedHasCall(node.test, source);
      if (negated !== null && containsMatchingGet(node.alternate, negated, source)) record(negated);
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
          isTestFile(file) ||
          isGeneratedFile(file, source.text) ||
          !source.text.includes(".has(") ||
          !source.text.includes(".get(")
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
        if (tsrs === null || candidates.length === 0) return;
        const matched = tsrs.run((file) => {
          const native = nativeTypes(file);
          const types = native.file.typesOf(candidates.map((item) => item.hasCall.receiver)) as (Type | undefined)[];
          return types.map((type) => isTargetCollectionWithoutUndefinedValue(native, type));
        });
        if (matched === null) return;
        for (const [index, candidate] of candidates.entries()) {
          if (matched[index] !== true) continue;
          context.report({
            node: candidate.hasCall.call,
            messageId: "noMapHasThenGet",
            data: { receiver: candidate.receiverText },
          });
        }
      },
    };
  },
});

function isTargetCollectionWithoutUndefinedValue(native: NativeTypes, type: Type | undefined): boolean {
  if (type === undefined) return false;
  const flags = native.sync.TypeFlags;
  const nonNullable = type.getNonNullableType();
  if ((nonNullable.flags & (flags.Any | flags.Unknown | flags.Never | flags.TypeParameter | flags.Union | flags.Intersection)) !== 0) {
    return false;
  }
  const symbol = nonNullable.getSymbol();
  if (symbol === undefined || !COLLECTION_NAMES.has(symbol.name)) return false;
  if (!MAP_NAMES.has(symbol.name)) {
    return symbol.declarations.length > 0 &&
      symbol.declarations.every(
        (decl) =>
          native.program.getSourceFileMetadataByPath(decl.path)?.isDefaultLibrary === true ||
          decl.path.includes("/node_modules/") ||
          decl.path.includes("\\node_modules\\"),
      );
  }
  if (!native.file.isDefaultLibrarySymbol(symbol) || !nonNullable.isTypeReference()) return false;
  const valueType = native.checker.getTypeArguments(nonNullable)[1];
  return valueType !== undefined && !typeAllowsUndefined(native, valueType);
}

function typeAllowsUndefined(native: NativeTypes, type: Type): boolean {
  const flags = native.sync.TypeFlags;
  return unionMembers(type).some((member) => (member.flags & (flags.Undefined | flags.Void | flags.Any | flags.Unknown)) !== 0);
}

function extractMethodCall(node: Node, method: string, source: SourceCode): HasCall | null {
  let expr = unwrapExpression(node);
  if (expr.type === "ChainExpression") expr = unwrapExpression(expr.expression);
  if (expr.type !== "CallExpression" || expr.optional) return null;
  const [arg, extra] = expr.arguments;
  if (arg === undefined || extra !== undefined || arg.type === "SpreadElement") return null;
  const callee = unwrapExpression(expr.callee);
  if (callee.type !== "MemberExpression" || callee.optional || getPropertyName(callee) !== method) return null;
  const receiver = unwrapExpression(callee.object);
  const key = unwrapExpression(arg);
  if (hasSideEffect(receiver, source) || hasSideEffect(key, source)) return null;
  return { call: expr, receiver, key };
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

function isFunctionBoundary(node: Node): boolean {
  return (
    node.type === "FunctionDeclaration" ||
    node.type === "FunctionExpression" ||
    node.type === "ArrowFunctionExpression"
  );
}

function statementsContainMatchingGet(statements: readonly ESTree.Statement[], hasCall: HasCall, source: SourceCode): boolean {
  for (const statement of statements) {
    const verdict = scanForMatchingGet(statement, hasCall, source);
    if (verdict === "found") return true;
    if (verdict === "mutated") return false;
  }
  return false;
}

function containsMatchingGet(root: Node, hasCall: HasCall, source: SourceCode): boolean {
  return scanForMatchingGet(root, hasCall, source) === "found";
}

function scanForMatchingGet(root: Node, hasCall: HasCall, source: SourceCode): ScanVerdict {
  let result: ScanVerdict = "none";

  function visit(node: Node): boolean {
    if (result !== "none") return true;
    if (isFunctionBoundary(node)) return false;

    if (node.type === "CallExpression") {
      const getCall = extractMethodCall(node, "get", source);
      if (getCall !== null && sameExpression(getCall.receiver, hasCall.receiver) && sameExpression(getCall.key, hasCall.key)) {
        result = "found";
        return true;
      }
      if (isCollectionMutation(node, hasCall.receiver)) {
        result = "mutated";
        return true;
      }
    }

    if (
      (node.type === "AssignmentExpression" && (writesExpression(node.left, hasCall.receiver) || writesExpression(node.left, hasCall.key))) ||
      (node.type === "UpdateExpression" && (writesExpression(node.argument, hasCall.receiver) || writesExpression(node.argument, hasCall.key)))
    ) {
      result = "mutated";
      return true;
    }

    return forEachOwnAstChild(node, visit, (key) => key !== "tokens" && key !== "comments");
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
  if (sameExpression(unwrappedTarget, expr)) return true;
  if (expr.type === "MemberExpression") return writesExpression(unwrappedTarget, unwrapExpression(expr.object));
  return false;
}

function isOnlySetOnSameKey(consequent: ESTree.Statement, hasCall: HasCall, source: SourceCode): boolean {
  const statements = consequent.type === "BlockStatement" ? consequent.body : [consequent];
  if (statements.length === 0) return false;
  let sawMatchingSet = false;
  for (const statement of statements) {
    if (statement.type === "ExpressionStatement") {
      const expr = unwrapExpression(statement.expression);
      if (expr.type === "CallExpression" && isMatchingSetCall(expr, hasCall, source)) {
        sawMatchingSet = true;
        continue;
      }
    }
    if (containsCollectionDeleteOrClear(statement, hasCall.receiver)) return false;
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

function containsCollectionDeleteOrClear(root: Node, receiver: Node): boolean {
  let mutated = false;
  function visit(node: Node): boolean {
    if (mutated) return true;
    if (isFunctionBoundary(node)) return false;
    if (node.type === "CallExpression") {
      const callee = unwrapExpression(node.callee);
      if (callee.type === "MemberExpression") {
        const name = getPropertyName(callee);
        if ((name === "delete" || name === "clear") && sameExpression(unwrapExpression(callee.object), receiver)) {
          mutated = true;
          return true;
        }
      }
    }
    return forEachOwnAstChild(node, visit, (key) => key !== "tokens" && key !== "comments");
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
