/**
 * @fileoverview no-boolean-state-soup — consolidate four or more boolean useState flags that change together into a discriminated union or reducer.
 */

import { defineRule, type ESTree, type Node, type SourceCode } from "../types.js";
import { isFunction, parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isStoryFile, isTestFile } from "../utils/paths.js";
import { isUseStateCall } from "../utils/react-prop-bindings.js";
import { enclosingFunction } from "../utils/stable-value-binding.js";
import { findVariable } from "../utils/static-string.js";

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
  readonly setter: ESTree.ArrayPattern["elements"][number] | undefined;
}

/** One `setFlag(value)`; `isReset` when it writes the flag's first value back. */
interface FlagWrite {
  readonly flag: BooleanStateCall;
  readonly owner: Node | null;
  readonly isReset: boolean;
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
  return { name: stateId.name, call: init, setter: declarator.id.elements[1] };
}

/**
 * Whether one function writes two of the flags and at least one write is no reset. Two flags whose setters are unused
 * or handed on, as in `onChange={setOpen}`, count as well: nobody sees here what writes them.
 */
function changesTogether(source: SourceCode, flags: readonly BooleanStateCall[]): boolean {
  const writes: FlagWrite[] = [];
  const unseen = flags.filter((flag) => {
    const uses = setterUses(source, flag);
    const initial = booleanLiteral(flag.call.arguments[0]);
    const calls = uses.map(parentOf).filter((call, index) => call?.type === "CallExpression" && call.callee === uses[index]);
    for (const call of calls) {
      if (call?.type !== "CallExpression") continue;
      writes.push({ flag, owner: enclosingFunction(call), isReset: initial !== null && booleanLiteral(call.arguments[0]) === initial });
    }
    return uses.length === 0 || uses.length > calls.length;
  });
  if (unseen.length > 1) return true;
  return writes.some((write) => !write.isReset &&
    writes.some((other) => other.flag !== write.flag && other.owner === write.owner));
}

function setterUses(source: SourceCode, { call, setter }: BooleanStateCall): readonly Node[] {
  if (setter?.type !== "Identifier") return [];
  const uses = findVariable(source.getScope(call), setter.name)?.references.flatMap(({ identifier, init }) => init === true ? [] : [identifier]) ?? [];
  return uses.filter((use) => !isDependency(use));
}

/** `useEffect(..., [setOpen])` lists the setter and writes nothing. */
function isDependency(use: Node): boolean {
  const list = parentOf(use);
  const hook = list?.type === "ArrayExpression" ? parentOf(list) : null;
  const body = hook?.type === "CallExpression" && hook.arguments[1] === list ? hook.arguments[0] : undefined;
  return body !== undefined && isFunction(body);
}

function booleanLiteral(node: Node | undefined): boolean | null {
  const value = node === undefined ? null : unwrapExpression(node);
  return value?.type === "Literal" && typeof value.value === "boolean" ? value.value : null;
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
      description: "Consolidate four or more boolean useState flags that change together into a discriminated union or reducer.",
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
      if (target === undefined || !changesTogether(context.sourceCode, booleans)) return;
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
