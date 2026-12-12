/**
 * @fileoverview no-none-passthrough-parameter — require a non-nullish parameter instead of accepting null or undefined only to return early.
 */

import { defineRule, type ESTree, type Identifier, type Node, type SourceCode } from "../types.js";
import { forEachOwnAstChild, outerExpression, parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { findVariable } from "../utils/static-string.js";

const NAME = "no-none-passthrough-parameter";
const MAX_SOURCE_LENGTH = 200_000;
const HOOK_NAME_RE = /^use[A-Z]/u;
const PASCAL_CASE_RE = /^[A-Z]/u;

type FnNode = ESTree.Function | ESTree.ArrowFunctionExpression;

interface NullableParamInfo {
  readonly param: Identifier;
  readonly acceptsBooleanOrNumber: boolean;
  readonly acceptsString: boolean;
}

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
        "Parameter `{{param}}` is declared nullable/optional only to return early on absence. Require a non-nullish `{{param}}` and let callers branch when no value is present.",
    },
  },
  createOnce(context) {
    let isTsxFile = false;

    function inspectFunction(node: FnNode): void {
      if (
        node.body?.type !== "BlockStatement" ||
        isCallbackArgument(node) ||
        isOverrideMethod(node) ||
        isPassedAsCallbackReference(node, context.sourceCode) ||
        isSelfRecursiveFunction(node)
      ) {
        return;
      }

      const fnName = functionDisplayName(node);
      if (fnName !== null && (HOOK_NAME_RE.test(fnName) || (isTsxFile && PASCAL_CASE_RE.test(fnName)))) return;

      const statements = node.body.body;
      if (statements.length < 2) return;
      const first = statements[0];
      if (first === undefined || first.type !== "IfStatement" || first.alternate !== null) return;

      const returnKind = trivialEarlyReturnKind(first.consequent);
      if (returnKind === null) return;

      const guard = guardedParameterName(first.test);
      if (guard === null) return;

      const paramInfo = findNullableParameter(node.params, guard.name);
      if (paramInfo === null) return;

      // `!p` also catches `false` and `0`, so only treat `!p` as a nullish passthrough when non-nullish type is not boolean/number.
      if (guard.isTruthyCheck && paramInfo.acceptsBooleanOrNumber) return;
      // Returning `""` is only a passthrough for string inputs.
      if (returnKind === "empty-string" && !paramInfo.acceptsString) return;

      // Skip React components that render JSX anywhere in their body.
      if (containsJsx(node.body)) return;

      const rest = statements.slice(1);
      if (!restUsesParamStrictly(paramInfo.param, rest, context.sourceCode)) return;

      context.report({
        node: paramInfo.param,
        messageId: "noNonePassthroughParameter",
        data: { param: paramInfo.param.name },
      });
    }

    return {
      before() {
        const source = context.sourceCode;
        const file = { filename: context.filename, cwd: context.cwd };
        isTsxFile = /\.[cm]?[jt]sx$/iu.test(context.filename);
        return (
          source.text.length <= MAX_SOURCE_LENGTH &&
          !isTestFile(file) &&
          !isGeneratedFile(file, source.text)
        );
      },
      FunctionDeclaration: inspectFunction,
      FunctionExpression: inspectFunction,
      ArrowFunctionExpression: inspectFunction,
    };
  },
});

function isCallbackArgument(node: FnNode): boolean {
  if (node.type === "FunctionDeclaration") return false;
  const outer = outerExpression(node);
  const parent = parentOf(outer);
  if (parent === null) return true;
  if (
    (parent.type === "VariableDeclarator" && parent.init === outer && parent.id.type === "Identifier") ||
    (parent.type === "MethodDefinition" && parent.value === outer && parent.kind === "method") ||
    (parent.type === "ExportDefaultDeclaration" && parent.declaration === outer)
  ) {
    return false;
  }
  return true;
}

function isOverrideMethod(node: FnNode): boolean {
  const parent = parentOf(outerExpression(node));
  if (parent?.type !== "MethodDefinition") return false;
  return (parent as { readonly override?: boolean }).override === true;
}

function isPassedAsCallbackReference(node: FnNode, source: SourceCode): boolean {
  const bindingId = localBindingIdentifier(node);
  if (bindingId === null) return false;
  const variable = findVariable(source.getScope(bindingId), bindingId.name);
  if (variable === null) return false;
  let sawCallbackRef = false;
  for (const ref of variable.references) {
    if (ref.identifier === bindingId || ref.isWrite()) continue;
    const outer = outerExpression(ref.identifier);
    const parent = parentOf(outer);
    if (parent === null) continue;
    const isDirectCall = parent.type === "CallExpression" && parent.callee === outer;
    if (!isDirectCall) {
      sawCallbackRef = true;
      break;
    }
  }
  return sawCallbackRef;
}

function isSelfRecursiveFunction(node: FnNode): boolean {
  const name = functionDisplayName(node);
  if (name === null) return false;
  const body = node.body;
  if (body === null) return false;
  let callsSelf = false;
  function visit(current: Node): boolean {
    if (callsSelf) return true;
    if (current.type === "CallExpression") {
      const callee = unwrapExpression(current.callee);
      if (callee.type === "Identifier" && callee.name === name) {
        callsSelf = true;
        return true;
      }
    }
    return forEachOwnAstChild(current, visit, (key) => key !== "tokens" && key !== "comments");
  }
  visit(body);
  return callsSelf;
}

function localBindingIdentifier(node: FnNode): Identifier | null {
  if (node.type === "FunctionDeclaration" && node.id !== null) {
    const parent = parentOf(node);
    if (parent?.type === "ExportNamedDeclaration" || parent?.type === "ExportDefaultDeclaration") return null;
    return node.id;
  }
  const outer = outerExpression(node);
  const parent = parentOf(outer);
  if (parent?.type === "VariableDeclarator" && parent.init === outer && parent.id.type === "Identifier") {
    const decl = parentOf(parent);
    const declParent = decl === null ? null : parentOf(decl);
    if (declParent?.type === "ExportNamedDeclaration") return null;
    return parent.id;
  }
  return null;
}

function functionDisplayName(node: FnNode): string | null {
  if (node.type === "FunctionDeclaration" && node.id !== null) return node.id.name;
  const parent = parentOf(outerExpression(node));
  if (parent?.type === "VariableDeclarator" && parent.id.type === "Identifier") return parent.id.name;
  if (parent?.type === "MethodDefinition" && parent.key.type === "Identifier") return parent.key.name;
  return null;
}

type EarlyReturnKind = "void" | "null" | "undefined" | "empty-string";

function trivialEarlyReturnKind(consequent: ESTree.Statement): EarlyReturnKind | null {
  const stmt =
    consequent.type === "BlockStatement"
      ? consequent.body.length === 1
        ? consequent.body[0]
        : undefined
      : consequent;
  if (stmt?.type !== "ReturnStatement") return null;
  if (stmt.argument === null) return "void";
  const arg = unwrapExpression(stmt.argument);
  if (arg.type === "Literal" && arg.value === null) return "null";
  if (arg.type === "Identifier" && arg.name === "undefined") return "undefined";
  if (arg.type === "Literal" && arg.value === "") return "empty-string";
  return null;
}

interface GuardMatch {
  readonly name: string;
  readonly isTruthyCheck: boolean;
}

function guardedParameterName(test: Node): GuardMatch | null {
  const expr = unwrapExpression(test);
  if (expr.type === "UnaryExpression" && expr.operator === "!") {
    const arg = unwrapExpression(expr.argument);
    return arg.type === "Identifier" ? { name: arg.name, isTruthyCheck: true } : null;
  }
  if (expr.type === "BinaryExpression") {
    const direct = nullishComparisonTarget(expr);
    if (direct !== null) return { name: direct, isTruthyCheck: false };
    const typeofTarget = typeofUndefinedTarget(expr);
    if (typeofTarget !== null) return { name: typeofTarget, isTruthyCheck: false };
    return null;
  }
  if (expr.type === "LogicalExpression" && expr.operator === "||") {
    const left = expr.left.type === "BinaryExpression" ? nullishComparisonTarget(expr.left) : null;
    const right = expr.right.type === "BinaryExpression" ? nullishComparisonTarget(expr.right) : null;
    if (left !== null && left === right) return { name: left, isTruthyCheck: false };
  }
  return null;
}

function nullishComparisonTarget(expr: Extract<Node, { type: "BinaryExpression" }>): string | null {
  if (expr.operator !== "===" && expr.operator !== "==") return null;
  const left = unwrapExpression(expr.left);
  const right = unwrapExpression(expr.right);
  if (left.type === "Identifier" && isNullOrUndefinedLiteral(right)) return left.name;
  if (right.type === "Identifier" && isNullOrUndefinedLiteral(left)) return right.name;
  return null;
}

function typeofUndefinedTarget(expr: Extract<Node, { type: "BinaryExpression" }>): string | null {
  if (expr.operator !== "===" && expr.operator !== "==") return null;
  const left = unwrapExpression(expr.left);
  const right = unwrapExpression(expr.right);
  if (
    left.type === "UnaryExpression" &&
    left.operator === "typeof" &&
    left.argument.type === "Identifier" &&
    right.type === "Literal" &&
    right.value === "undefined"
  ) {
    return left.argument.name;
  }
  if (
    right.type === "UnaryExpression" &&
    right.operator === "typeof" &&
    right.argument.type === "Identifier" &&
    left.type === "Literal" &&
    left.value === "undefined"
  ) {
    return right.argument.name;
  }
  return null;
}

function isNullOrUndefinedLiteral(node: Node): boolean {
  return (node.type === "Literal" && node.value === null) || (node.type === "Identifier" && node.name === "undefined");
}

function findNullableParameter(params: readonly ESTree.ParamPattern[], name: string): NullableParamInfo | null {
  for (const param of params) {
    if (param.type !== "Identifier" || param.name !== name) continue;
    const annotation = param.typeAnnotation?.typeAnnotation;
    const isOptional = (param as { readonly optional?: boolean }).optional === true;
    const hasNullishType = annotation !== undefined && annotationIncludesNullish(annotation);
    if (!isOptional && !hasNullishType) return null;
    const acceptsBooleanOrNumber = annotation !== undefined && annotationIncludesBooleanOrNumber(annotation);
    const acceptsString = annotation !== undefined && annotationIncludesString(annotation);
    return { param, acceptsBooleanOrNumber, acceptsString };
  }
  return null;
}

function annotationIncludesNullish(node: Node): boolean {
  if (node.type === "TSNullKeyword" || node.type === "TSUndefinedKeyword") return true;
  if (node.type === "TSUnionType") {
    return node.types.some((member) => member.type === "TSNullKeyword" || member.type === "TSUndefinedKeyword");
  }
  return false;
}

function annotationIncludesBooleanOrNumber(node: Node): boolean {
  const members = node.type === "TSUnionType" ? node.types : [node];
  return members.some(
    (member) =>
      member.type === "TSBooleanKeyword" ||
      member.type === "TSNumberKeyword" ||
      member.type === "TSBigIntKeyword" ||
      member.type === "TSUnknownKeyword" ||
      member.type === "TSAnyKeyword" ||
      (member.type === "TSLiteralType" &&
        member.literal.type === "Literal" &&
        (typeof member.literal.value === "boolean" || typeof member.literal.value === "number")),
  );
}

function annotationIncludesString(node: Node): boolean {
  const members = node.type === "TSUnionType" ? node.types : [node];
  return members.some(
    (member) =>
      member.type === "TSStringKeyword" ||
      (member.type === "TSLiteralType" && member.literal.type === "Literal" && typeof member.literal.value === "string"),
  );
}

function containsJsx(root: Node): boolean {
  let found = false;
  function visit(node: Node): boolean {
    if (found) return true;
    if (node.type === "JSXElement" || node.type === "JSXFragment") {
      found = true;
      return true;
    }
    return forEachOwnAstChild(node, visit, (key) => key !== "tokens" && key !== "comments");
  }
  visit(root);
  return found;
}

function restUsesParamStrictly(
  param: Identifier,
  rest: readonly ESTree.Statement[],
  source: SourceCode,
): boolean {
  const variable = findVariable(source.getScope(param), param.name);
  if (variable === null) return false;
  const firstRest = rest[0];
  if (firstRest === undefined) return false;
  const restStart = firstRest.range[0];
  let readCount = 0;
  for (const reference of variable.references) {
    if (reference.identifier === param || reference.identifier.range[0] < restStart) continue;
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
  if (parent.type === "BinaryExpression" && (parent.operator === "===" || parent.operator === "!==" || parent.operator === "==" || parent.operator === "!=")) {
    const sibling = parent.left === outer ? unwrapExpression(parent.right) : unwrapExpression(parent.left);
    return isNullOrUndefinedLiteral(sibling);
  }
  return false;
}
