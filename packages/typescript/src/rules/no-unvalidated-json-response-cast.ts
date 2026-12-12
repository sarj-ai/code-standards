/**
 * @fileoverview no-unvalidated-json-response-cast — Require Zod runtime validation before typing HTTP JSON responses or JSON.parse output.
 */

import { defineRule, type ESTree, type Node } from "../types.js";
import { outerExpression, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { enclosingFunction, stableConstInitializer } from "../utils/stable-value-binding.js";
import { getPropertyName } from "../utils/static-string.js";

const NAME = "no-unvalidated-json-response-cast";
const DESCRIPTION = "Require Zod runtime validation before typing HTTP JSON responses or JSON.parse output.";
const PARSE_METHODS: ReadonlySet<string> = new Set(["parse", "parseAsync", "safeParse", "safeParseAsync"]);

type FunctionNode = ESTree.Function | ESTree.ArrowFunctionExpression;

function isSafeCastTarget(typeAnnotation: ESTree.TSType): boolean {
  if (typeAnnotation.type === "TSUnknownKeyword") return true;
  return (
    typeAnnotation.type === "TSTypeReference" &&
    typeAnnotation.typeName.type === "Identifier" &&
    typeAnnotation.typeName.name === "const"
  );
}

function isResponseJsonCall(node: Node): boolean {
  const value = unwrapExpression(node);
  if (value.type === "AwaitExpression") return isResponseJsonCall(value.argument);
  return (
    value.type === "CallExpression" &&
    value.arguments.length === 0 &&
    value.callee.type === "MemberExpression" &&
    getPropertyName(value.callee) === "json"
  );
}

function isJsonParseCall(node: Node): boolean {
  const value = unwrapExpression(node);
  if (value.type !== "CallExpression" || value.callee.type !== "MemberExpression" || getPropertyName(value.callee) !== "parse") {
    return false;
  }
  const receiver = unwrapExpression(value.callee.object);
  return receiver.type === "Identifier" && receiver.name === "JSON";
}

function isValidationCall(node: Node): boolean {
  const value = unwrapExpression(node);
  if (value.type === "AwaitExpression") return isValidationCall(value.argument);
  if (value.type !== "CallExpression" || value.callee.type !== "MemberExpression" || isJsonParseCall(value)) {
    return false;
  }
  const method = getPropertyName(value.callee);
  return method !== null && PARSE_METHODS.has(method);
}

function promiseTypeParamNames(fn: FunctionNode): ReadonlySet<string> {
  const typeParams = fn.typeParameters?.params;
  if (typeParams === undefined || typeParams.length === 0) return new Set();
  const returnType = fn.returnType?.typeAnnotation;
  if (
    returnType?.type !== "TSTypeReference" ||
    returnType.typeName.type !== "Identifier" ||
    returnType.typeName.name !== "Promise"
  ) {
    return new Set();
  }
  const arg = returnType.typeArguments?.params[0];
  if (arg?.type !== "TSTypeReference" || arg.typeName.type !== "Identifier") return new Set();
  const paramNames = new Set(typeParams.map((param) => param.name.name));
  return paramNames.has(arg.typeName.name) ? new Set([arg.typeName.name]) : new Set();
}

function isCastToTypeParam(node: Node, typeParams: ReadonlySet<string>): boolean {
  if (node.type !== "TSAsExpression" && node.type !== "TSTypeAssertion") return false;
  const target = node.typeAnnotation;
  return target.type === "TSTypeReference" && target.typeName.type === "Identifier" && typeParams.has(target.typeName.name);
}

function isNullishLiteral(node: Node): boolean {
  const value = unwrapExpression(node);
  if (value.type === "Literal" && value.value === null) return true;
  return value.type === "Identifier" && value.name === "undefined";
}

export default defineRule({
  meta: {
    type: "problem",
    docs: { description: DESCRIPTION, url: docsUrl(NAME) },
    schema: [],
    messages: {
      unvalidatedJsonResponseCast:
        "Do not assert the type of `response.json()` directly; validate the payload with a Zod schema (`schema.parse(...)` or `schema.safeParse(...)`).",
      unvalidatedJsonParseCast:
        "Do not assert the type of `JSON.parse()` directly; validate the parsed value with a Zod schema (`schema.parse(...)` or `schema.safeParse(...)`).",
      unvalidatedGenericJsonReturn:
        "Do not return unvalidated `response.json()` or `null as T` from a generic `Promise<T>` helper; accept a Zod schema (`z.ZodType<T>`) or expose a dedicated void method.",
    },
  },
  createOnce(context) {
    const reported = new Set<Node>();

    function jsonSourceKind(node: Node, seen = new Set<Node>()): "responseJson" | "jsonParse" | null {
      const value = unwrapExpression(node);
      if (seen.has(value)) return null;
      seen.add(value);
      if (isJsonParseCall(value)) return "jsonParse";
      if (isResponseJsonCall(value)) return "responseJson";
      if (isValidationCall(value)) return null;
      if (value.type === "AwaitExpression") return jsonSourceKind(value.argument, seen);
      if (value.type === "Identifier") {
        const init = stableConstInitializer(context.sourceCode, value)?.value;
        return init !== undefined ? jsonSourceKind(init, seen) : null;
      }
      return null;
    }

    function checkAssertion(node: ESTree.TSAsExpression | ESTree.TSTypeAssertion): void {
      if (isSafeCastTarget(node.typeAnnotation)) return;
      const kind = jsonSourceKind(node.expression);
      if (kind === null) return;
      reported.add(node);
      context.report({
        node,
        messageId: kind === "responseJson" ? "unvalidatedJsonResponseCast" : "unvalidatedJsonParseCast",
      });
    }

    function checkReturnExpression(expr: Node, reportNode: Node, fn: FunctionNode): void {
      const typeParams = promiseTypeParamNames(fn);
      if (typeParams.size === 0 || isValidationCall(expr)) return;
      if (isCastToTypeParam(expr, typeParams) && !reported.has(expr)) {
        const inner = (expr as ESTree.TSAsExpression | ESTree.TSTypeAssertion).expression;
        if (isNullishLiteral(inner)) {
          reported.add(expr);
          context.report({ node: reportNode, messageId: "unvalidatedGenericJsonReturn" });
          return;
        }
      }
      if (jsonSourceKind(expr) !== null) {
        const outer = outerExpression(expr);
        if (reported.has(outer)) return;
        reported.add(reportNode);
        context.report({ node: reportNode, messageId: "unvalidatedGenericJsonReturn" });
      }
    }

    return {
      before() {
        reported.clear();
        return !isTestFile(context) && !isGeneratedFile(context, context.sourceCode.text);
      },
      TSAsExpression: checkAssertion,
      TSTypeAssertion: checkAssertion,
      ReturnStatement(node) {
        if (node.argument === null) return;
        const fn = enclosingFunction(node);
        if (fn === null) return;
        checkReturnExpression(node.argument, node.argument, fn);
      },
      ArrowFunctionExpression(node) {
        if (node.body.type === "BlockStatement") return;
        checkReturnExpression(node.body, node.body, node);
      },
    };
  },
});
