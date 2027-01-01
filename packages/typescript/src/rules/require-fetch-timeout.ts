/**
 * @fileoverview require-fetch-timeout — a `fetch` with no signal hangs for as long as the upstream stalls, holding the caller open with it.
 *
 * Port of the 18.x `require-fetch-timeout` rule. Untyped.
 */

import { defineRule, type ESTree, type Node, type ObjectPropertyNode, type SourceCode, type TsVariable } from "../types.js";
import { isWrittenOrDeleted, parentOf, unwrapExpression } from "../utils/ast.js";
import { splitIdentifier } from "../utils/comments.js";
import { docsUrl } from "../utils/docs-url.js";
import { nativeFetchReference } from "../utils/native-fetch-reference.js";
import { hasNodeRuntimeProof, isScriptFile, isTestFile, matchesAnyPattern } from "../utils/paths.js";
import { isConstDeclaration, stableConstInitializer } from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName, staticPropertyName, staticString } from "../utils/static-string.js";
import { deadlineEndsBeforeBody } from "./_deadline-ends-before-body.js";
import { importBinding } from "./_import-binding.js";
import { privateCalls } from "./_type-shapes-closed-callers.js";

const NAME = "require-fetch-timeout";

type Identifier = Extract<Node, { type: "Identifier" }>;
type EmptySignal = "null" | "undefined";
type SignalState = EmptySignal | "absent" | "unknown";
type FunctionNode = ESTree.Function | ESTree.ArrowFunctionExpression;
interface FetchImport {
  readonly module: string;
  readonly export: string;
}

type Options = readonly [{ allowIn?: readonly string[]; fetchImports?: readonly FetchImport[] }?];

/** Helpers that call each other would otherwise be followed along every path. */
const MAX_FORWARDS = 3;
const URL_START = /^(?:\/|https?:)/;
/** An imported helper can return a Request, so only a name that promises a URL counts. */
const URL_BUILDER = /^(?!.*\breq).*\b(?:base|endpoint|href|path|ur[il])\b/;

function emptySignal(
  expression: Node,
  resolvesToGlobal: (identifier: Identifier) => boolean,
): EmptySignal | null {
  const value = unwrapExpression(expression);
  if (value.type === "Literal" && value.value === null)
    return "null";
  if (
    value.type === "Identifier" &&
    value.name === "undefined" &&
    resolvesToGlobal(value)
  )
    return "undefined";
  if (
    value.type === "UnaryExpression" &&
    value.operator === "void"
  ) {
    const argument = unwrapExpression(value.argument);
    if (argument.type === "Literal" && argument.value === 0)
      return "undefined";
  }
  return null;
}

function initSignalState(
  argument: Node,
  resolvesToGlobal: (identifier: Identifier) => boolean,
  sourceCode: SourceCode,
  spreadState: (value: Node) => SignalState,
): SignalState {
  const init = unwrapExpression(argument);
  if (init.type !== "ObjectExpression") return "unknown";
  let state: SignalState = "absent";
  for (const prop of init.properties) {
    if (prop.type === "SpreadElement") {
      const spread = spreadState(prop.argument);
      if (spread !== "absent") state = spread;
      continue;
    }
    if (prop.kind !== "init" || hasUnprovedPrototype(prop)) return "unknown";
    const name = staticPropertyName(prop, sourceCode);
    if (name === "signal") {
      state = !prop.method
        ? (emptySignal(prop.value, resolvesToGlobal) ?? "unknown")
        : "unknown";
    } else if (
      !prop.computed &&
      name === "__proto__" &&
      state === "absent"
    ) {
      state = "unknown";
    } else if (prop.computed && name === null) {
      state = "unknown";
    }
  }
  return state;
}

function hasUnprovedPrototype(property: ObjectPropertyNode): boolean {
  if (
    property.computed ||
    property.method ||
    property.shorthand ||
    getPropertyName(property) !== "__proto__"
  )
    return false;
  const prototype = unwrapExpression(property.value);
  if (prototype.type === "Literal" && prototype.value === null)
    return false;
  if (prototype.type !== "ObjectExpression") return true;
  return prototype.properties.some(
    (member) =>
      member.type === "SpreadElement" ||
      member.kind !== "init" ||
      (!member.computed && getPropertyName(member) === "__proto__") ||
      (member.computed && member.key.type !== "Literal"),
  );
}

/** A string or URL object, which cannot carry a signal as a forwarded Request can. */
function isUrl(
  argument: Node,
  resolvesToGlobal: (identifier: Identifier) => boolean,
  sourceCode: SourceCode,
): boolean {
  const node = unwrapExpression(argument);
  switch (node.type) {
    case "Literal":
      return typeof node.value === "string";
    case "TemplateLiteral":
    case "BinaryExpression":
      return true;
    case "MemberExpression":
      return getPropertyName(node) === "href";
    case "NewExpression":
      return node.callee.type === "Identifier" && node.callee.name === "URL" && resolvesToGlobal(node.callee);
    case "Identifier": {
      const name = findVariable(sourceCode.getScope(node), node.name)?.defs[0]?.name;
      if (name?.type === "Identifier" && isUrlType(name.typeAnnotation?.typeAnnotation, resolvesToGlobal)) return true;
      const value = stableConstInitializer(sourceCode, node)?.value;
      return value !== undefined && isUrl(value, resolvesToGlobal, sourceCode);
    }
    case "CallExpression":
      return returnsUrl(node, resolvesToGlobal, sourceCode);
    default:
      return false;
  }
}

/** `string`, `URL` or both. */
function isUrlType(type: ESTree.TSType | undefined, resolvesToGlobal: (identifier: Identifier) => boolean): boolean {
  if (type?.type === "TSUnionType") return type.types.every((part) => isUrlType(part, resolvesToGlobal));
  return type?.type === "TSStringKeyword" || (type?.type === "TSTypeReference" &&
    type.typeName.type === "Identifier" && type.typeName.name === "URL" && resolvesToGlobal(type.typeName));
}

function returnsUrl(
  call: ESTree.CallExpression,
  resolvesToGlobal: (identifier: Identifier) => boolean,
  sourceCode: SourceCode,
): boolean {
  const { callee } = call;
  if (callee.type === "Identifier" && callee.name === "String" && resolvesToGlobal(callee)) return true;
  const local = localFunction(callee, sourceCode);
  if (local !== null) return local.returnType?.typeAnnotation.type === "TSStringKeyword";
  const [path] = call.arguments;
  return getPropertyName(callee) === "toString" ||
    (call.arguments.length === 1 && path !== undefined && isUrlBuilder(call) && URL_START.test(leadingText(path)));
}

function isUrlBuilder({ callee }: ESTree.CallExpression): boolean {
  const name = callee.type === "Identifier" ? callee.name : getPropertyName(callee);
  return URL_BUILDER.test(splitIdentifier(name ?? "").join(" "));
}

function leadingText(node: Node): string {
  const value = unwrapExpression(node);
  return value.type === "TemplateLiteral" ? (value.quasis[0]?.value.cooked ?? "") : (staticString(value) ?? "");
}

function localFunction(callee: Node, sourceCode: SourceCode): FunctionNode | null {
  const definition = callee.type === "Identifier" ? findVariable(sourceCode.getScope(callee), callee.name)?.defs[0] : null;
  const value = definition?.type === "FunctionName" ? definition.node
    : definition?.type === "Variable" && isConstDeclaration(definition.parent) ? (definition.node as ESTree.VariableDeclarator).init : null;
  return value?.type === "FunctionDeclaration" || value?.type === "ArrowFunctionExpression" || value?.type === "FunctionExpression"
    ? value : null;
}

/** `ref.name = …` for a statically named field other than `signal` and `__proto__`. */
function writesNonSignalField(ref: Node): boolean {
  const member = parentOf(ref);
  if (member?.type !== "MemberExpression" || member.object !== ref || member.computed) return false;
  const assignment = parentOf(member);
  return member.property.type === "Identifier" &&
    member.property.name !== "signal" &&
    member.property.name !== "__proto__" &&
    assignment?.type === "AssignmentExpression" &&
    assignment.left === member;
}

function isConfiguredFetch(callee: Node, imports: readonly FetchImport[], sourceCode: SourceCode): boolean {
  const member = callee.type === "MemberExpression" ? callee : null;
  const binding = importBinding(sourceCode, member?.object ?? callee);
  if (binding === null || (member !== null) !== (binding.namespace === true)) return false;
  const name = member === null ? binding.imported : staticPropertyName(member, sourceCode);
  return imports.some((entry) => entry.module === binding.source && entry.export === name);
}

export default defineRule({
  meta: {
    defaultOptions: [{}],
    type: "problem",
    docs: {
      description:
        "Require an explicit abort signal on analyzable native fetch calls and configured fetch clients.",
      url: docsUrl(NAME),
    },
    schema: [
      {
        type: "object",
        additionalProperties: false,
        properties: {
          allowIn: {
            description:
              "Glob patterns for wrapper modules exempt from the rule. Matched against the ABSOLUTE file path, so anchor with a `**/` prefix (e.g. `**/http-client.ts`).",
            type: "array",
            items: { type: "string" },
          },
          fetchImports: {
            description: "Exact imports of fetch-compatible clients that rely on the caller's signal.",
            type: "array",
            items: {
              type: "object",
              additionalProperties: false,
              required: ["module", "export"],
              properties: {
                module: { type: "string", minLength: 1 },
                export: { type: "string", minLength: 1 },
              },
            },
          },
        },
      },
    ],
    messages: {
      missingSignal:
        "This `fetch()` has no explicit abort signal. Pass `AbortSignal.timeout(ms)` for a deadline, or an owner-managed signal for cancellation.",
      missingClientSignal:
        "This fetch client call has no explicit abort signal. Pass `AbortSignal.timeout(ms)` for a deadline, or an owner-managed signal for cancellation.",
      deadlineEndsEarly:
        "This deadline is cleared before the body is read, so a stalled response can hang forever. Pass `AbortSignal.timeout(ms)`, which covers the body too.",
    },
  },
  createOnce(context) {
    let sourceCode: SourceCode;
    let fetchImports: readonly FetchImport[];

    /** True when `identifier` resolves to the global (no local binding shadows it). */
    function resolvesToGlobal(identifier: Identifier): boolean {
      const scope = sourceCode.getScope(identifier);
      const variable = findVariable(scope, identifier.name);
      return variable === null || variable.defs.length === 0;
    }

    /** The signal in an init, also when it is a parameter that only calls in this file fill. */
    function signalState(value: Node, input: Node | undefined, seen: readonly TsVariable[] = []): SignalState {
      const init = unwrapExpression(value);
      const spreadState = (spread: Node): SignalState => signalState(spread, input, seen);
      if (init.type !== "Identifier") return initSignalState(init, resolvesToGlobal, sourceCode, spreadState);
      const variable = findVariable(sourceCode.getScope(init), init.name);
      const definition = variable?.defs[0];
      if (variable === null || definition?.type !== "Parameter") return localConstInitSignalState(init, spreadState);
      if (seen.includes(variable)) return "absent";
      if (seen.length >= MAX_FORWARDS) return "unknown";
      const owner = definition.node as FunctionNode;
      const parameters = owner.params.filter((parameter) => parameter.type !== "Identifier" || parameter.name !== "this");
      const index = parameters.findIndex((parameter) => parameter === definition.name);
      const calls = index < 0 || !isTextInput(input) || !onlyReadsInit(variable) ? [] : privateCalls(owner, sourceCode);
      const isUnsigned = calls.length > 0 && calls.every(({ arguments: { [index]: passed } }) => passed === undefined ||
        emptySignal(passed, resolvesToGlobal) !== null || signalState(passed, input, [...seen, variable]) === "absent");
      return isUnsigned ? "absent" : "unknown";
    }

    /** Prove a same-scope const object cannot acquire a signal before use. */
    function localConstInitSignalState(
      identifier: Identifier,
      spreadState: (value: Node) => SignalState,
    ): SignalState {
      const variable = findVariable(
        sourceCode.getScope(identifier),
        identifier.name,
      );
      if (variable?.defs.length !== 1) return "unknown";
      const definition = variable.defs[0];
      if (definition?.type !== "Variable") return "unknown";
      const declarator = definition.node as ESTree.VariableDeclarator;
      const init = declarator.init;
      if (
        (definition.parent as ESTree.VariableDeclaration).kind !== "const" ||
        init === null ||
        unwrapExpression(init).type !== "ObjectExpression"
      ) {
        return "unknown";
      }
      for (const { identifier: ref } of variable.references) {
        if (ref !== identifier && ref !== definition.name && !writesNonSignalField(ref)) return "unknown";
      }
      return initSignalState(init, resolvesToGlobal, sourceCode, spreadState);
    }

    /** Without an init, a forwarded Request keeps its own signal, so the input has to be text. */
    function isTextInput(input: Node | undefined): boolean {
      return input !== undefined && (isUrl(input, resolvesToGlobal, sourceCode) ||
        (input.type === "CallExpression" && isUrlBuilder(input) && localFunction(input.callee, sourceCode) === null));
    }

    /** Reads of other fields than the signal, spreads, fetch calls and one level of helpers in this file add no deadline. */
    function onlyReadsInit(variable: TsVariable, { followsCalls } = { followsCalls: true }): boolean {
      return variable.references.every(({ identifier }) => {
        const use = parentOf(identifier);
        if (use?.type === "MemberExpression") return (getPropertyName(use) !== "signal" && !isWrittenOrDeleted(use)) || writesNonSignalField(identifier);
        if (use?.type === "SpreadElement") return true;
        if (use?.type !== "CallExpression") return false;
        if (nativeFetchReference(use.callee, sourceCode)) return true;
        const helper = followsCalls ? localFunction(use.callee, sourceCode) : null;
        const parameter = helper?.params[use.arguments.findIndex((argument) => argument === identifier)];
        const received = parameter?.type === "Identifier" ? findVariable(sourceCode.getScope(parameter), parameter.name) : null;
        return received !== null && onlyReadsInit(received, { followsCalls: false });
      });
    }

    function isForwardedRequest(
      argument: ESTree.Argument,
    ): boolean {
      let value = unwrapExpression(argument);
      if (value.type === "Identifier") {
        const binding = findVariable(
          sourceCode.getScope(value),
          value.name,
        );
        const definition =
          binding?.defs.length === 1 ? binding.defs[0] : undefined;
        if (definition?.type !== "Variable") return false;
        const init = (definition.node as ESTree.VariableDeclarator).init;
        if (
          (definition.parent as ESTree.VariableDeclaration).kind !== "const" ||
          init === null ||
          binding?.references.some(
            (reference) => reference.isWrite() && reference.init !== true,
          )
        )
          return false;
        value = unwrapExpression(init);
      }
      if (value.type !== "NewExpression") return false;
      const callee = unwrapExpression(value.callee);
      return (
        callee.type === "Identifier" &&
        callee.name === "Request" &&
        resolvesToGlobal(callee)
      );
    }

    return {
      before() {
        sourceCode = context.sourceCode;
        // `isTestFile` knows jscodeshift's `__testfixtures__/` spelling, so the
        // local pattern this rule used to keep for it decided nothing.
        const file = { filename: context.filename, cwd: context.cwd };
        if (isTestFile(file) || (isScriptFile(file) && !hasNodeRuntimeProof(sourceCode))) return false;
        const options = context.options[0] as Options[0];
        fetchImports = options?.fetchImports ?? [];
        const allowIn = options?.allowIn ?? [];
        return !(allowIn.length > 0 && matchesAnyPattern(context.filename, allowIn));
      },
      CallExpression(node: ESTree.CallExpression): void {
        const unwrappedNodeCallee = unwrapExpression(node.callee);
        const native = nativeFetchReference(unwrappedNodeCallee, sourceCode);
        if (!native && (fetchImports.length === 0 || !isConfiguredFetch(unwrappedNodeCallee, fetchImports, sourceCode))) {
          return;
        }

        // Proxy passthrough: a lone non-string argument is a Request (or
        // equivalent) being forwarded — the inbound request owns the
        // lifetime, and a fresh signal cannot be attached without an init.
        const [first, rawInit] = node.arguments;
        if (!native && (first === undefined || rawInit?.type === "SpreadElement")) return;
        const init =
          rawInit === undefined ? undefined : unwrapExpression(rawInit);
        const state =
          init === undefined
            ? "unknown"
            : signalState(init, first);
        if (
          first !== undefined &&
          ((node.arguments.length === 1 &&
            !isUrl(first, resolvesToGlobal, sourceCode)) ||
            (isForwardedRequest(first) && state !== "null"))
        ) {
          return;
        }

        if (
          init === undefined ||
          state !== "unknown" ||
          (first !== undefined &&
            isUrl(first, resolvesToGlobal, sourceCode) &&
            emptySignal(init, resolvesToGlobal) !== null)
        ) {
          context.report({ node, messageId: native ? "missingSignal" : "missingClientSignal" });
          return;
        }
        const signal = init.type === "ObjectExpression"
          ? init.properties.findLast((prop) => prop.type === "SpreadElement" || staticPropertyName(prop, sourceCode) === "signal") : undefined;
        if (native && signal?.type === "Property" && deadlineEndsBeforeBody(node, signal.value, sourceCode))
          context.report({ node, messageId: "deadlineEndsEarly" });
      },
    };
  },
});
