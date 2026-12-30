/**
 * @fileoverview no-boolean-state-soup — consolidate four or more independent boolean useState flags into a discriminated union or reducer.
 */

import { defineRule, type ESTree } from "../types.js";
import { unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isStoryFile, isTestFile } from "../utils/paths.js";
import { getPropertyName } from "../utils/static-string.js";

const NAME = "no-boolean-state-soup";
const DEFAULT_MAX = 4;
const BOOLEAN_BINARY_OPERATORS: ReadonlySet<string> = new Set([
  "===",
  "!==",
  "==",
  "!=",
  "<",
  "<=",
  ">",
  ">=",
  "in",
  "instanceof",
]);

type FnNode = ESTree.Function | ESTree.ArrowFunctionExpression;

interface BooleanStateCall {
  readonly name: string;
  readonly call: ESTree.CallExpression;
}

function readMaxOption(options: readonly unknown[]): number {
  const first = options[0];
  if (typeof first === "object" && first !== null && "max" in first) {
    const raw = (first as { readonly max?: unknown }).max;
    if (typeof raw === "number" && Number.isSafeInteger(raw) && raw >= 2) return raw;
  }
  return DEFAULT_MAX;
}

function collectBooleanStates(body: ESTree.BlockStatement): BooleanStateCall[] {
  const states: BooleanStateCall[] = [];
  for (const statement of body.body) {
    if (statement.type !== "VariableDeclaration") continue;
    for (const declarator of statement.declarations) {
      const entry = extractBooleanState(declarator);
      if (entry !== null) states.push(entry);
    }
  }
  return states;
}

function extractBooleanState(declarator: ESTree.VariableDeclarator): BooleanStateCall | null {
  if (declarator.init === null || declarator.id.type !== "ArrayPattern") return null;
  const stateId = declarator.id.elements[0];
  if (stateId?.type !== "Identifier") return null;
  const init = unwrapExpression(declarator.init);
  if (init.type !== "CallExpression" || !isUseStateCall(init) || !isBooleanStateCall(init)) return null;
  return { name: stateId.name, call: init };
}

function isUseStateCall(call: ESTree.CallExpression): boolean {
  const callee = unwrapExpression(call.callee);
  if (callee.type === "Identifier") return callee.name === "useState";
  return callee.type === "MemberExpression" && getPropertyName(callee) === "useState";
}

function isBooleanStateCall(call: ESTree.CallExpression): boolean {
  const declared = call.typeArguments?.params[0];
  if (declared?.type === "TSUnionType" && isSentinelUnion(declared)) return false;
  const firstArg = call.arguments[0];
  if (firstArg !== undefined && firstArg.type !== "SpreadElement") {
    const unwrapped = unwrapExpression(firstArg);
    if (isBooleanExpression(unwrapped) || isBooleanLazyInitializer(unwrapped)) return true;
  }
  const typeArgs = call.typeArguments;
  if (typeArgs?.params.length === 1 && typeArgs.params[0]?.type === "TSBooleanKeyword") {
    return true;
  }
  return false;
}

function isBooleanLiteral(type: ESTree.TSType): boolean {
  return type.type === "TSLiteralType" && type.literal.type === "Literal" && typeof type.literal.value === "boolean";
}

/** If both booleans are possible, the hook can still store a flag alongside a separate payload. */
function isSentinelUnion(type: ESTree.TSUnionType): boolean {
  let sentinels = 0;
  let payloads = 0;
  function visit(part: ESTree.TSType): boolean {
    if (part.type === "TSUnionType") return part.types.every(visit);
    if (isBooleanLiteral(part)) {
      sentinels++;
      return true;
    }
    payloads++;
    return excludesBoolean(part);
  }
  return visit(type) && sentinels === 1 && payloads > 0;
}

/** An unresolved name could alias a boolean. Only accept shapes that exclude it. */
function excludesBoolean(type: ESTree.TSType): boolean {
  switch (type.type) {
    case "TSIntersectionType":
      return type.types.every(excludesBoolean);
    case "TSTypeLiteral":
      return type.members.length > 0 && type.members.every((member) =>
        member.type === "TSPropertySignature" && !member.computed &&
        member.key.type === "Identifier" && !(member.key.name in Boolean.prototype));
    case "TSTypeOperator":
      return type.operator === "readonly" && excludesBoolean(type.typeAnnotation);
    case "TSLiteralType":
      return !isBooleanLiteral(type);
    case "TSFunctionType":
    case "TSArrayType":
    case "TSTupleType":
    case "TSStringKeyword":
    case "TSNumberKeyword":
    case "TSBigIntKeyword":
    case "TSSymbolKeyword":
    case "TSObjectKeyword":
      return true;
    default:
      return false;
  }
}

function isBooleanLazyInitializer(node: ESTree.Node): boolean {
  if ((node.type !== "ArrowFunctionExpression" && node.type !== "FunctionExpression") || node.async || node.generator || node.params.length !== 0 || node.body === null) return false;
  if (node.body.type !== "BlockStatement") return isBooleanExpression(node.body);
  const [first] = node.body.body;
  return (
    node.body.body.length === 1 &&
    first?.type === "ReturnStatement" &&
    first.argument !== null &&
    isBooleanExpression(first.argument)
  );
}

function isBooleanExpression(node: ESTree.Node): boolean {
  const unwrapped = unwrapExpression(node);
  return (
    (unwrapped.type === "Literal" && typeof unwrapped.value === "boolean") ||
    (unwrapped.type === "UnaryExpression" && unwrapped.operator === "!") ||
    (unwrapped.type === "BinaryExpression" && BOOLEAN_BINARY_OPERATORS.has(unwrapped.operator)) ||
    (unwrapped.type === "CallExpression" &&
      unwrapped.callee.type === "Identifier" &&
      unwrapped.callee.name === "Boolean")
  );
}

export default defineRule({
  meta: {
    type: "suggestion",
    docs: {
      description: "Consolidate four or more independent boolean useState flags into a discriminated union or reducer.",
      url: docsUrl(NAME),
    },
    schema: [
      {
        type: "object",
        properties: {
          max: { type: "integer", minimum: 2 },
        },
        additionalProperties: false,
      },
    ],
    messages: {
      booleanStateSoup:
        "This component declares {{count}} independent boolean `useState` flags ({{names}}). Model mutually exclusive states with a discriminated union, `useReducer`, or `useActionState` to eliminate impossible state combinations.",
    },
  },
  createOnce(context) {
    let maxBooleans = DEFAULT_MAX;

    function checkFn(node: FnNode): void {
      if (node.body?.type !== "BlockStatement") return;
      const booleans = collectBooleanStates(node.body);
      if (booleans.length < maxBooleans) return;
      const target = booleans[maxBooleans - 1];
      if (target === undefined) return;
      context.report({
        node: target.call,
        messageId: "booleanStateSoup",
        data: {
          count: String(booleans.length),
          names: booleans.map((entry) => entry.name).join(", "),
        },
      });
    }

    return {
      before() {
        const file = { filename: context.filename, cwd: context.cwd };
        if (
          isTestFile(file) ||
          isGeneratedFile(file, context.sourceCode.text) ||
          isStoryFile(file) ||
          !context.sourceCode.text.includes("useState")
        ) {
          return false;
        }
        maxBooleans = readMaxOption(context.options);
        return true;
      },
      FunctionDeclaration: checkFn,
      FunctionExpression: checkFn,
      ArrowFunctionExpression: checkFn,
    };
  },
});
