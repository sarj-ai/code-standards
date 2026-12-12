/**
 * @fileoverview no-length-guard-index-zero — destructure the first array element instead of guarding length and re-checking index zero.
 */

import type { Type } from "tsrs/sync";

import { defineRule, type ESTree, type Identifier, type Node, type SourceCode } from "../types.js";
import { forEachOwnAstChild, outerExpression, parentOf, unwrapExpression } from "../utils/ast.js";
import { nativeTypes, type NativeTypes, unionMembers } from "../utils/checked-native-source.js";
import { docsUrl } from "../utils/docs-url.js";
import { hasSideEffect } from "../utils/has-side-effect.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { writtenMember } from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName, staticValue } from "../utils/static-string.js";
import { type TsrsServices, tsrsServices } from "../utils/tsrs-services.js";

const NAME = "no-length-guard-index-zero";
const MAX_SOURCE_LENGTH = 200_000;
const ARRAY_MUTATORS: ReadonlySet<string> = new Set([
  "push",
  "pop",
  "shift",
  "unshift",
  "splice",
  "reverse",
  "sort",
  "fill",
]);
const ARRAY_LIKE_DOM_TYPES: ReadonlySet<string> = new Set([
  "FileList",
  "NodeList",
  "NodeListOf",
  "HTMLCollection",
  "HTMLCollectionOf",
]);

type ScanVerdict = "found" | "mutated" | "none";
type ReadContext = "statement" | "expression";

interface LengthGuard {
  readonly reportNode: Node;
  readonly target: Node;
  readonly singleton: boolean;
}

interface Candidate {
  readonly guard: LengthGuard;
  readonly targetText: string;
}

export default defineRule({
  meta: {
    type: "suggestion",
    docs: {
      description: "Destructure the first array element and narrow it instead of guarding length and re-checking index zero.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      noLengthGuardIndexZero:
        "Checking `{{target}}.length` before reading `{{target}}[0]` with a non-null assertion, optional chain, fallback, or extra guard drops the witness. Destructure `const [first] = {{target}}` and narrow `first !== undefined` instead.",
      noSingletonLengthGuardIndexZero:
        "Checking `{{target}}.length === 1` before reading `{{target}}[0]` with extra narrowing drops the witness. Destructure `const [only, extra] = {{target}}` and check `only !== undefined && extra === undefined` instead.",
    },
  },
  createOnce(context) {
    let tsrs: TsrsServices | null = null;
    let candidates: Candidate[] = [];
    let reported = new Set<Node>();

    function record(guard: LengthGuard): void {
      if (reported.has(guard.reportNode)) return;
      reported.add(guard.reportNode);
      candidates.push({ guard, targetText: context.sourceCode.getText(guard.target) });
    }

    function checkIfStatement(node: ESTree.IfStatement): void {
      const source = context.sourceCode;
      for (const guard of positiveLengthGuards(node.test, source)) {
        if (containsBlindIndexZeroRead(node.consequent, guard.target, source, "statement")) record(guard);
      }
      const emptyGuard = negativeLengthGuard(node.test, source);
      if (emptyGuard === null) return;
      if (node.alternate !== null) {
        if (containsBlindIndexZeroRead(node.alternate, emptyGuard.target, source, "statement")) record(emptyGuard);
        return;
      }
      if (!alwaysExits(node.consequent)) return;
      const following = followingStatements(node);
      if (following.length > 0 && statementsContainBlindIndexZeroRead(following, emptyGuard.target, source)) {
        record(emptyGuard);
      }
    }

    function checkLogicalExpression(node: ESTree.LogicalExpression): void {
      const source = context.sourceCode;
      if (node.operator === "&&") {
        for (const guard of positiveLengthGuards(node.left, source)) {
          if (containsBlindIndexZeroRead(node.right, guard.target, source, "expression")) record(guard);
        }
      } else if (node.operator === "||") {
        const emptyGuard = negativeLengthGuard(node.left, source);
        if (emptyGuard !== null && containsBlindIndexZeroRead(node.right, emptyGuard.target, source, "expression")) {
          record(emptyGuard);
        }
      }
    }

    function checkConditionalExpression(node: ESTree.ConditionalExpression): void {
      const source = context.sourceCode;
      for (const guard of positiveLengthGuards(node.test, source)) {
        if (containsBlindIndexZeroRead(node.consequent, guard.target, source, "expression")) record(guard);
      }
      const emptyGuard = negativeLengthGuard(node.test, source);
      if (emptyGuard !== null && containsBlindIndexZeroRead(node.alternate, emptyGuard.target, source, "expression")) {
        record(emptyGuard);
      }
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
          !source.text.includes(".length") ||
          !source.text.includes("[0]")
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
          const types = native.file.typesOf(candidates.map((item) => item.guard.target)) as (Type | undefined)[];
          return types.map((type) => isIndexableArrayWithoutUndefined(native, type));
        });
        if (matched === null) return;
        for (const [index, candidate] of candidates.entries()) {
          if (matched[index] !== true) continue;
          context.report({
            node: candidate.guard.reportNode,
            messageId: candidate.guard.singleton ? "noSingletonLengthGuardIndexZero" : "noLengthGuardIndexZero",
            data: { target: candidate.targetText },
          });
        }
      },
    };
  },
});

function isIndexableArrayWithoutUndefined(native: NativeTypes, type: Type | undefined): boolean {
  if (type === undefined) return false;
  const flags = native.sync.TypeFlags;
  const nonNullable = type.getNonNullableType();
  if ((nonNullable.flags & (flags.Any | flags.Unknown | flags.Never | flags.StringLike | flags.TypeParameter)) !== 0) {
    return false;
  }
  if (native.checker.isArrayType(nonNullable)) {
    const elementType = nonNullable.isTypeReference()
      ? native.checker.getTypeArguments(nonNullable)[0]
      : nonNullable.getNumberIndexType();
    return elementType !== undefined && !typeAllowsUndefined(native, elementType);
  }
  if (native.checker.isTupleType(nonNullable)) {
    const elementType = nonNullable.getNumberIndexType();
    return elementType !== undefined && !typeAllowsUndefined(native, elementType);
  }
  const symbol = nonNullable.getSymbol();
  return symbol !== undefined && ARRAY_LIKE_DOM_TYPES.has(symbol.name);
}

function typeAllowsUndefined(native: NativeTypes, type: Type): boolean {
  const flags = native.sync.TypeFlags;
  return unionMembers(type).some((member) => (member.flags & (flags.Undefined | flags.Void | flags.Any | flags.Unknown)) !== 0);
}

function lengthTarget(node: Node, source: SourceCode): Node | null {
  let expr = unwrapExpression(node);
  if (expr.type === "ChainExpression") expr = unwrapExpression(expr.expression);
  if (expr.type !== "MemberExpression" || expr.optional || getPropertyName(expr) !== "length") return null;
  const target = unwrapExpression(expr.object);
  return hasSideEffect(target, source) ? null : target;
}

function normalizeLengthComparison(
  expr: Extract<Node, { type: "BinaryExpression" }>,
  source: SourceCode,
): { readonly target: Node; readonly op: string; readonly value: number } | null {
  const leftTarget = lengthTarget(expr.left, source);
  if (leftTarget !== null) {
    const rhs = staticValue(expr.right)?.value;
    if (typeof rhs === "number") return { target: leftTarget, op: expr.operator, value: rhs };
  }
  const rightTarget = lengthTarget(expr.right, source);
  if (rightTarget !== null) {
    const lhs = staticValue(expr.left)?.value;
    if (typeof lhs === "number") return { target: rightTarget, op: flipComparison(expr.operator), value: lhs };
  }
  return null;
}

function flipComparison(op: string): string {
  switch (op) {
    case "<":
      return ">";
    case "<=":
      return ">=";
    case ">":
      return "<";
    case ">=":
      return "<=";
    default:
      return op;
  }
}

function positiveLengthGuards(node: Node, source: SourceCode): LengthGuard[] {
  const unwrapped = unwrapExpression(node);
  if (unwrapped.type === "LogicalExpression" && unwrapped.operator === "&&") {
    return [...positiveLengthGuards(unwrapped.left, source), ...positiveLengthGuards(unwrapped.right, source)];
  }
  const directTarget = lengthTarget(unwrapped, source);
  if (directTarget !== null) return [{ reportNode: unwrapped, target: directTarget, singleton: false }];
  if (unwrapped.type !== "BinaryExpression") return [];
  const cmp = normalizeLengthComparison(unwrapped, source);
  if (cmp === null) return [];
  if (
    (cmp.op === ">" && cmp.value === 0) ||
    (cmp.op === ">=" && cmp.value === 1) ||
    ((cmp.op === "!==" || cmp.op === "!=") && cmp.value === 0)
  ) {
    return [{ reportNode: unwrapped, target: cmp.target, singleton: false }];
  }
  if ((cmp.op === "===" || cmp.op === "==") && cmp.value === 1) {
    return [{ reportNode: unwrapped, target: cmp.target, singleton: true }];
  }
  return [];
}

function negativeLengthGuard(node: Node, source: SourceCode): LengthGuard | null {
  const unwrapped = unwrapExpression(node);
  if (unwrapped.type === "UnaryExpression" && unwrapped.operator === "!") {
    const target = lengthTarget(unwrapped.argument, source);
    return target === null ? null : { reportNode: unwrapped, target, singleton: false };
  }
  if (unwrapped.type !== "BinaryExpression") return null;
  const cmp = normalizeLengthComparison(unwrapped, source);
  if (cmp === null) return null;
  if (
    ((cmp.op === "===" || cmp.op === "==" || cmp.op === "<=") && cmp.value === 0) ||
    (cmp.op === "<" && cmp.value === 1)
  ) {
    return { reportNode: unwrapped, target: cmp.target, singleton: false };
  }
  if ((cmp.op === "!==" || cmp.op === "!=") && cmp.value === 1) {
    return { reportNode: unwrapped, target: cmp.target, singleton: true };
  }
  return null;
}

function isFunctionBoundary(node: Node): boolean {
  return (
    node.type === "FunctionDeclaration" ||
    node.type === "FunctionExpression" ||
    node.type === "ArrowFunctionExpression"
  );
}

function statementsContainBlindIndexZeroRead(
  statements: readonly ESTree.Statement[],
  target: Node,
  source: SourceCode,
): boolean {
  for (const statement of statements) {
    const verdict = scanForBlindIndexZero(statement, target, source, "statement");
    if (verdict === "found") return true;
    if (verdict === "mutated") return false;
  }
  return false;
}

function containsBlindIndexZeroRead(
  root: Node,
  target: Node,
  source: SourceCode,
  readContext: ReadContext,
): boolean {
  return scanForBlindIndexZero(root, target, source, readContext) === "found";
}

function scanForBlindIndexZero(
  root: Node,
  target: Node,
  source: SourceCode,
  readContext: ReadContext,
): ScanVerdict {
  let result: ScanVerdict = "none";

  function visit(node: Node): boolean {
    if (result !== "none") return true;
    if (isFunctionBoundary(node)) return false;

    if (node.type === "MemberExpression" && isIndexZeroReadOf(node, target) && isBlindNarrowedRead(node, source, readContext)) {
      result = "found";
      return true;
    }

    if (
      (node.type === "CallExpression" && isArrayMutation(node, target)) ||
      (node.type === "AssignmentExpression" && writesExpression(node.left, target))
    ) {
      result = "mutated";
      return true;
    }

    return forEachOwnAstChild(node, visit, (key) => key !== "tokens" && key !== "comments");
  }

  visit(root);
  return result;
}

function isIndexZeroReadOf(node: ESTree.MemberExpression, target: Node): boolean {
  if (!node.computed || node.optional || writtenMember(node)) return false;
  return staticValue(node.property)?.value === 0 && sameExpression(unwrapExpression(node.object), target);
}

function isBlindNarrowedRead(
  member: ESTree.MemberExpression,
  source: SourceCode,
  readContext: ReadContext,
): boolean {
  const directParent = parentOf(member);
  // 1. Non-null assertion: `arr[0]!`
  if (directParent?.type === "TSNonNullExpression" && directParent.expression === member) return true;

  const subject = outerExpression(member);
  const parent = parentOf(subject);
  if (parent === null) return false;

  // 2. Fallback coalescing: `arr[0] ?? fallback` or `arr[0] || fallback`
  if (parent.type === "LogicalExpression" && (parent.operator === "??" || parent.operator === "||") && parent.left === subject) {
    return true;
  }

  // Inside inline `&&`/`||`/`?:` expressions, `arr.length === 1 && arr[0]?.prop` cannot bind a destructured local inline.
  if (readContext === "expression") return false;

  // 3. Optional chaining in a statement branch: `arr[0]?.foo` or `arr[0]?.()`
  if (isOptionalAccessOn(subject, parent)) return true;

  // 4. Assigned to a local `const x = arr[0]` that is then redundantly checked (`if (!x)`, `x === undefined`, `x?.`, `x ??`, `x!`)
  return parent.type === "VariableDeclarator" && parent.init === subject && parent.id.type === "Identifier" && hasRedundantNullishCheckOnBinding(parent.id, source);
}

function isOptionalAccessOn(subject: Node, parent: Node): boolean {
  return (
    (parent.type === "MemberExpression" && parent.object === subject && parent.optional) ||
    (parent.type === "CallExpression" && parent.callee === subject && parent.optional)
  );
}

function hasRedundantNullishCheckOnBinding(identifier: Identifier, source: SourceCode): boolean {
  const variable = findVariable(source.getScope(identifier), identifier.name);
  if (variable === null) return false;
  return variable.references.some(
    (reference) => reference.identifier !== identifier && !reference.isWrite() && isBlindReferenceUse(reference.identifier),
  );
}

function isBlindReferenceUse(id: Node): boolean {
  const directParent = parentOf(id);
  if (directParent?.type === "TSNonNullExpression" && directParent.expression === id) return true;
  const outer = outerExpression(id);
  const parent = parentOf(outer);
  if (parent === null) return false;
  return (
    isOptionalAccessOn(outer, parent) ||
    (parent.type === "LogicalExpression" && parent.operator === "??" && parent.left === outer) ||
    isPresenceGuardOnIdentifier(outer, parent)
  );
}

function isPresenceGuardOnIdentifier(outer: Node, parent: Node): boolean {
  if (
    (parent.type === "UnaryExpression" && parent.operator === "!" && parent.argument === outer) ||
    (parent.type === "IfStatement" && parent.test === outer) ||
    (parent.type === "ConditionalExpression" && parent.test === outer)
  ) {
    return true;
  }
  if (parent.type === "BinaryExpression" && (parent.operator === "===" || parent.operator === "!==" || parent.operator === "==" || parent.operator === "!=")) {
    const sibling = parent.left === outer ? unwrapExpression(parent.right) : unwrapExpression(parent.left);
    return (sibling.type === "Identifier" && sibling.name === "undefined") || (sibling.type === "Literal" && sibling.value === null);
  }
  return false;
}

function isArrayMutation(call: ESTree.CallExpression, target: Node): boolean {
  const callee = unwrapExpression(call.callee);
  if (callee.type !== "MemberExpression") return false;
  const name = getPropertyName(callee);
  return name !== null && ARRAY_MUTATORS.has(name) && sameExpression(unwrapExpression(callee.object), target);
}

function writesExpression(left: Node, target: Node): boolean {
  const unwrappedLeft = unwrapExpression(left);
  if (sameExpression(unwrappedLeft, target)) return true;
  return target.type === "MemberExpression" && writesExpression(unwrappedLeft, unwrapExpression(target.object));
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
  if (statement.type === "BlockStatement") return statement.body.some((item) => alwaysExits(item));
  return statement.type === "IfStatement" && statement.alternate !== null && alwaysExits(statement.consequent) && alwaysExits(statement.alternate);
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
    default:
      return false;
  }
}
