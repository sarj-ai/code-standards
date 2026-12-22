/**
 * @fileoverview no-none-passthrough-parameter — require a non-nullish parameter instead of accepting null or undefined only to return early.
 */

import { defineRule, type ESTree, type Identifier, type Node, type SourceCode } from "../types.js";
import { forEachAstChild, outerExpression, parentOf, unwrapExpression, type VisitorKeys } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { findVariable } from "../utils/static-string.js";

const NAME = "no-none-passthrough-parameter";
const MAX_SOURCE_LENGTH = 200_000;
const HOOK_NAME_RE = /^use[A-Z]/u;
const PASCAL_CASE_RE = /^[A-Z]/u;
const TSX_FILE_RE = /\.[cm]?[jt]sx$/iu;
const PURE_TS_FILE_RE = /\.[cm]?ts$/iu;

type FnNode = ESTree.Function | ESTree.ArrowFunctionExpression;
type EarlyReturnKind = "void" | "null" | "undefined";
type ValueReturnKind = "null" | "undefined";
type StrictEqualityOp = "===" | "!==";
type LooseEqualityOp = "==" | "!=";

interface GuardMatch {
  readonly name: string;
  readonly guardsNull: boolean;
  readonly guardsUndefined: boolean;
  readonly isTruthyCheck: boolean;
}

interface PassthroughCandidate {
  readonly guard: GuardMatch;
  readonly useStart: number;
  readonly useEnd: number;
}

interface NullableParamInfo {
  readonly param: Identifier;
  readonly acceptsNull: boolean;
  readonly acceptsUndefined: boolean;
  readonly acceptsBooleanOrNumber: boolean;
}

type SelfCallTarget =
  | { readonly kind: "function"; readonly name: string }
  | { readonly kind: "method"; readonly name: string; readonly isPrivate: boolean };

export default defineRule({
  meta: {
    type: "suggestion",
    docs: {
      description: "Require a non-nullish parameter instead of accepting null or undefined only to return early.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      noNonePassthroughParameter:
        "Parameter `{{param}}` is declared nullable/optional only to return null, undefined, or void on absence. Require a non-nullish `{{param}}` and let callers branch when no value is present.",
    },
  },
  createOnce(context) {
    let isTsxFile = false;
    let isPureTsFile = false;

    function inspectFunction(node: FnNode): void {
      if (node.params.length === 0 || node.body === null) return;

      const candidate = extractPassthroughCandidate(node.body);
      if (candidate === null) return;

      const paramInfo = findNullableParameter(node.params, candidate.guard.name);
      if (paramInfo === null || !guardCoversParameter(paramInfo, candidate.guard) || isExemptFunction(node, isTsxFile)) {
        return;
      }

      const source = context.sourceCode;
      if (
        isPassedAsCallbackReference(node, source) ||
        isSelfRecursiveFunction(node, source.visitorKeys) ||
        (!isPureTsFile && containsJsx(node.body, source.visitorKeys)) ||
        !usesParamStrictlyInRange(paramInfo.param, candidate.useStart, candidate.useEnd, source)
      ) {
        return;
      }

      context.report({
        node: paramInfo.param,
        messageId: "noNonePassthroughParameter",
        data: { param: paramInfo.param.name },
      });
    }

    return {
      before() {
        const source = context.sourceCode;
        if (source.text.length > MAX_SOURCE_LENGTH || !/if|\?|&&/u.test(source.text)) {
          return false;
        }
        const file = { filename: context.filename, cwd: context.cwd };
        if (isTestFile(file) || isGeneratedFile(file, source.text)) return false;
        isTsxFile = TSX_FILE_RE.test(context.filename);
        isPureTsFile = PURE_TS_FILE_RE.test(context.filename);
        return true;
      },
      FunctionDeclaration: inspectFunction,
      FunctionExpression: inspectFunction,
      ArrowFunctionExpression: inspectFunction,
    };
  },
});

function extractPassthroughCandidate(body: ESTree.FunctionBody | ESTree.Expression): PassthroughCandidate | null {
  if (body.type !== "BlockStatement") return extractConditionalCandidate(body);

  const [first, second] = body.body;
  if (first === undefined) return null;
  if (second === undefined) {
    return first.type === "ReturnStatement" && first.argument !== null
      ? extractConditionalCandidate(first.argument)
      : null;
  }

  const last = body.body[body.body.length - 1];
  if (
    last === undefined ||
    first.type !== "IfStatement" ||
    first.alternate !== null ||
    trivialEarlyReturnKind(first.consequent) === null
  ) {
    return null;
  }

  const guard = guardedParameterName(first.test);
  return guard === null ? null : { guard, useStart: second.range[0], useEnd: last.range[1] };
}

function extractConditionalCandidate(expr: Node): PassthroughCandidate | null {
  const unwrapped = unwrapExpression(expr);
  if (unwrapped.type === "LogicalExpression" && unwrapped.operator === "&&") {
    const left = unwrapExpression(unwrapped.left);
    const guard = left.type === "Identifier" ? presentParameterName(left) : null;
    return guard === null ? null : { guard, useStart: unwrapped.right.range[0], useEnd: unwrapped.right.range[1] };
  }
  if (unwrapped.type !== "ConditionalExpression") return null;

  if (trivialValueReturnKind(unwrapped.consequent) !== null) {
    const guard = guardedParameterName(unwrapped.test);
    if (guard !== null) {
      return { guard, useStart: unwrapped.alternate.range[0], useEnd: unwrapped.alternate.range[1] };
    }
  }

  if (trivialValueReturnKind(unwrapped.alternate) !== null) {
    const guard = presentParameterName(unwrapped.test);
    if (guard !== null) {
      return { guard, useStart: unwrapped.consequent.range[0], useEnd: unwrapped.consequent.range[1] };
    }
  }

  return null;
}

function trivialEarlyReturnKind(consequent: ESTree.Statement): EarlyReturnKind | null {
  const stmt =
    consequent.type === "BlockStatement"
      ? consequent.body.length === 1
        ? consequent.body[0]
        : undefined
      : consequent;
  if (stmt?.type !== "ReturnStatement") return null;
  if (stmt.argument === null) return "void";
  return trivialValueReturnKind(stmt.argument);
}

function guardedParameterName(test: Node): GuardMatch | null {
  const expr = unwrapExpression(test);
  if (expr.type === "UnaryExpression" && expr.operator === "!") {
    const arg = unwrapExpression(expr.argument);
    return arg.type === "Identifier"
      ? { name: arg.name, guardsNull: true, guardsUndefined: true, isTruthyCheck: true }
      : null;
  }
  if (expr.type === "BinaryExpression") return binaryAbsenceTest(expr);
  if (expr.type === "LogicalExpression" && expr.operator === "||") {
    const leftExpr = unwrapExpression(expr.left);
    const rightExpr = unwrapExpression(expr.right);
    const left = leftExpr.type === "BinaryExpression" ? binaryAbsenceTest(leftExpr) : null;
    const right = rightExpr.type === "BinaryExpression" ? binaryAbsenceTest(rightExpr) : null;
    if (left !== null && right !== null && left.name === right.name) {
      return {
        name: left.name,
        guardsNull: left.guardsNull || right.guardsNull,
        guardsUndefined: left.guardsUndefined || right.guardsUndefined,
        isTruthyCheck: false,
      };
    }
  }
  return null;
}

function binaryAbsenceTest(expr: Extract<Node, { type: "BinaryExpression" }>): GuardMatch | null {
  return nullishComparison(expr, "===", "==") ?? typeofUndefinedTarget(expr, "===", "==");
}

function presentParameterName(test: Node): GuardMatch | null {
  const expr = unwrapExpression(test);
  if (expr.type === "Identifier") {
    return { name: expr.name, guardsNull: true, guardsUndefined: true, isTruthyCheck: true };
  }
  if (expr.type === "BinaryExpression") return binaryPresenceTest(expr);
  if (expr.type === "LogicalExpression" && expr.operator === "&&") {
    const leftExpr = unwrapExpression(expr.left);
    const rightExpr = unwrapExpression(expr.right);
    const left = leftExpr.type === "BinaryExpression" ? binaryPresenceTest(leftExpr) : null;
    const right = rightExpr.type === "BinaryExpression" ? binaryPresenceTest(rightExpr) : null;
    if (left !== null && right !== null && left.name === right.name) {
      return {
        name: left.name,
        guardsNull: left.guardsNull || right.guardsNull,
        guardsUndefined: left.guardsUndefined || right.guardsUndefined,
        isTruthyCheck: false,
      };
    }
  }
  return null;
}

function binaryPresenceTest(expr: Extract<Node, { type: "BinaryExpression" }>): GuardMatch | null {
  return nullishComparison(expr, "!==", "!=") ?? typeofUndefinedTarget(expr, "!==", "!=");
}

function nullishComparison(
  expr: Extract<Node, { type: "BinaryExpression" }>,
  strictOp: StrictEqualityOp,
  looseOp: LooseEqualityOp,
): GuardMatch | null {
  if (expr.operator !== strictOp && expr.operator !== looseOp) return null;
  const left = unwrapExpression(expr.left);
  const right = unwrapExpression(expr.right);
  const pair = matchNullishPair(left, right) ?? matchNullishPair(right, left);
  if (pair === null) return null;
  const isLoose = expr.operator === looseOp;
  return {
    name: pair.name,
    guardsNull: isLoose || pair.kind === "null",
    guardsUndefined: isLoose || pair.kind === "undefined",
    isTruthyCheck: false,
  };
}

function matchNullishPair(
  candidate: Node,
  literal: Node,
): { readonly name: string; readonly kind: ValueReturnKind } | null {
  if (candidate.type !== "Identifier") return null;
  const kind = trivialValueReturnKind(literal);
  return kind === null ? null : { name: candidate.name, kind };
}

function typeofUndefinedTarget(
  expr: Extract<Node, { type: "BinaryExpression" }>,
  strictOp: StrictEqualityOp,
  looseOp: LooseEqualityOp,
): GuardMatch | null {
  if (expr.operator !== strictOp && expr.operator !== looseOp) return null;
  const left = unwrapExpression(expr.left);
  const right = unwrapExpression(expr.right);
  const name = matchTypeofUndefined(left, right) ?? matchTypeofUndefined(right, left);
  return name === null ? null : { name, guardsNull: false, guardsUndefined: true, isTruthyCheck: false };
}

function matchTypeofUndefined(typeofSide: Node, literalSide: Node): string | null {
  if (
    typeofSide.type === "UnaryExpression" &&
    typeofSide.operator === "typeof" &&
    typeofSide.argument.type === "Identifier" &&
    literalSide.type === "Literal" &&
    literalSide.value === "undefined"
  ) {
    return typeofSide.argument.name;
  }
  return null;
}

function trivialValueReturnKind(node: Node): ValueReturnKind | null {
  const arg = unwrapExpression(node);
  if (arg.type === "Literal" && arg.value === null) return "null";
  if (arg.type === "Identifier" && arg.name === "undefined") return "undefined";
  return null;
}

function findNullableParameter(params: readonly ESTree.ParamPattern[], name: string): NullableParamInfo | null {
  for (const param of params) {
    if (param.type !== "Identifier" || param.name !== name) continue;
    const rawAnnotation = param.typeAnnotation?.typeAnnotation;
    const isOptional = Boolean(param.optional);
    const members = rawAnnotation === undefined ? [] : collectUnionMembers(rawAnnotation);
    const acceptsNull = members.some((member) => member.type === "TSNullKeyword");
    const acceptsUndefined = isOptional || members.some((member) => member.type === "TSUndefinedKeyword");
    if (!acceptsNull && !acceptsUndefined) return null;
    const acceptsBooleanOrNumber = members.some(isBooleanOrNumberType);
    return { param, acceptsNull, acceptsUndefined, acceptsBooleanOrNumber };
  }
  return null;
}

function collectUnionMembers(node: Node): readonly Node[] {
  const unwrapped = unwrapType(node);
  if (unwrapped.type !== "TSUnionType") return [unwrapped];
  const members: Node[] = [];
  for (const member of unwrapped.types) {
    const inner = unwrapType(member);
    if (inner.type === "TSUnionType") {
      members.push(...collectUnionMembers(inner));
    } else {
      members.push(inner);
    }
  }
  return members;
}

function unwrapType(node: Node): Node {
  let current = node;
  while (current.type === "TSParenthesizedType") current = current.typeAnnotation;
  return current;
}

function isBooleanOrNumberType(member: Node): boolean {
  return (
    member.type === "TSBooleanKeyword" ||
    member.type === "TSNumberKeyword" ||
    member.type === "TSBigIntKeyword" ||
    member.type === "TSUnknownKeyword" ||
    member.type === "TSAnyKeyword" ||
    (member.type === "TSLiteralType" &&
      member.literal.type === "Literal" &&
      (typeof member.literal.value === "boolean" || typeof member.literal.value === "number"))
  );
}

function guardCoversParameter(paramInfo: NullableParamInfo, guard: GuardMatch): boolean {
  return (
    (!paramInfo.acceptsNull || guard.guardsNull) &&
    (!paramInfo.acceptsUndefined || guard.guardsUndefined) &&
    !(guard.isTruthyCheck && paramInfo.acceptsBooleanOrNumber)
  );
}

function isExemptFunction(node: FnNode, isTsxFile: boolean): boolean {
  if (isCallbackArgument(node) || isContractConstrainedMethod(node)) return true;
  const fnName = functionDisplayName(node);
  return fnName !== null && (HOOK_NAME_RE.test(fnName) || (isTsxFile && PASCAL_CASE_RE.test(fnName)));
}

function isCallbackArgument(node: FnNode): boolean {
  if (node.type === "FunctionDeclaration") return false;
  const outer = outerExpression(node);
  const parent = parentOf(outer);
  if (parent === null) return true;
  return !(
    (parent.type === "VariableDeclarator" && parent.init === outer && parent.id.type === "Identifier") ||
    (parent.type === "MethodDefinition" && parent.value === outer && parent.kind === "method") ||
    (parent.type === "ExportDefaultDeclaration" && parent.declaration === outer)
  );
}

function isContractConstrainedMethod(node: FnNode): boolean {
  const parent = parentOf(outerExpression(node));
  if (parent?.type !== "MethodDefinition") return false;
  if (parent.override === true) return true;
  if (parent.static || parent.key.type === "PrivateIdentifier" || parent.accessibility === "private") return false;
  const classBody = parentOf(parent);
  const owner = classBody === null ? null : parentOf(classBody);
  if (owner?.type !== "ClassDeclaration" && owner?.type !== "ClassExpression") return false;
  return owner.superClass !== null || (owner.implements?.length ?? 0) > 0;
}

function functionDisplayName(node: FnNode): string | null {
  if (node.type === "FunctionDeclaration" && node.id !== null) return node.id.name;
  const parent = parentOf(outerExpression(node));
  if (parent?.type === "VariableDeclarator" && parent.id.type === "Identifier") return parent.id.name;
  if (parent?.type === "MethodDefinition" && parent.key.type === "Identifier") return parent.key.name;
  return null;
}

function isPassedAsCallbackReference(node: FnNode, source: SourceCode): boolean {
  const bindingId = bindingIdentifier(node);
  if (bindingId === null) return false;
  const variable = findVariable(source.getScope(bindingId), bindingId.name);
  if (variable === null) return false;
  for (const ref of variable.references) {
    if (ref.identifier === bindingId || ref.isWrite()) continue;
    const outer = outerExpression(ref.identifier);
    const parent = parentOf(outer);
    if (
      parent === null ||
      parent.type === "ExportSpecifier" ||
      parent.type === "ExportDefaultDeclaration" ||
      parent.type === "TSTypeQuery"
    ) {
      continue;
    }
    const isDirectCall =
      (parent.type === "CallExpression" || parent.type === "NewExpression") && parent.callee === outer;
    if (!isDirectCall) return true;
  }
  return false;
}

function bindingIdentifier(node: FnNode): Identifier | null {
  if (node.type === "FunctionDeclaration" && node.id !== null) return node.id;
  const outer = outerExpression(node);
  const parent = parentOf(outer);
  if (parent?.type === "VariableDeclarator" && parent.init === outer && parent.id.type === "Identifier") {
    return parent.id;
  }
  return null;
}

function isSelfRecursiveFunction(node: FnNode, visitorKeys: VisitorKeys): boolean {
  const target = selfCallTarget(node);
  if (target === null || node.body === null) return false;
  const selfTarget: SelfCallTarget = target;
  function visit(current: Node): boolean {
    if (current.type === "CallExpression" && isSelfCall(unwrapExpression(current.callee), selfTarget)) return true;
    return forEachAstChild(current, visitorKeys, visit);
  }
  return visit(node.body);
}

function selfCallTarget(node: FnNode): SelfCallTarget | null {
  if (node.type === "FunctionDeclaration" && node.id !== null) {
    return { kind: "function", name: node.id.name };
  }
  const parent = parentOf(outerExpression(node));
  if (parent?.type === "VariableDeclarator" && parent.id.type === "Identifier") {
    return { kind: "function", name: parent.id.name };
  }
  if (parent?.type === "MethodDefinition") {
    if (parent.key.type === "Identifier" && !parent.computed) {
      return { kind: "method", name: parent.key.name, isPrivate: false };
    }
    if (parent.key.type === "PrivateIdentifier") {
      return { kind: "method", name: parent.key.name, isPrivate: true };
    }
  }
  if (node.type === "FunctionExpression" && node.id !== null) {
    return { kind: "function", name: node.id.name };
  }
  return null;
}

function isSelfCall(callee: Node, target: SelfCallTarget): boolean {
  if (target.kind === "function") {
    return callee.type === "Identifier" && callee.name === target.name;
  }
  if (
    callee.type !== "MemberExpression" ||
    callee.computed ||
    unwrapExpression(callee.object).type !== "ThisExpression"
  ) {
    return false;
  }
  return target.isPrivate
    ? callee.property.type === "PrivateIdentifier" && callee.property.name === target.name
    : callee.property.type === "Identifier" && callee.property.name === target.name;
}

function containsJsx(root: Node, visitorKeys: VisitorKeys): boolean {
  function visit(node: Node): boolean {
    if (node.type === "JSXElement" || node.type === "JSXFragment") return true;
    return forEachAstChild(node, visitorKeys, visit);
  }
  return visit(root);
}

function usesParamStrictlyInRange(
  param: Identifier,
  rangeStart: number,
  rangeEnd: number,
  source: SourceCode,
): boolean {
  const variable = findVariable(source.getScope(param), param.name);
  if (variable === null) return false;
  let readCount = 0;
  for (const reference of variable.references) {
    if (reference.identifier === param) continue;
    const start = reference.identifier.range[0];
    if (start < rangeStart || start >= rangeEnd) continue;
    if (reference.isWrite() || isNullishTestOnReference(reference.identifier)) return false;
    readCount += 1;
  }
  return readCount > 0;
}

function isNullishTestOnReference(identifier: Node): boolean {
  const outer = outerExpression(identifier);
  const parent = parentOf(outer);
  if (parent === null) return false;
  if (
    (parent.type === "MemberExpression" && parent.object === outer && parent.optional) ||
    (parent.type === "CallExpression" && parent.callee === outer && parent.optional) ||
    (parent.type === "LogicalExpression" && parent.operator === "??" && parent.left === outer)
  ) {
    return true;
  }
  if (
    parent.type === "BinaryExpression" &&
    (parent.operator === "===" || parent.operator === "!==" || parent.operator === "==" || parent.operator === "!=")
  ) {
    const sibling = parent.left === outer ? unwrapExpression(parent.right) : unwrapExpression(parent.left);
    return trivialValueReturnKind(sibling) !== null;
  }
  return false;
}
