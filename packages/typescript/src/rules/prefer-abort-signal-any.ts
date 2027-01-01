/**
 * @fileoverview prefer-abort-signal-any — a listener that forwards an abort to a new controller misses an abort that came first.
 *
 * Syntactic, within the function that receives the signal. Whether the signal can be aborted by then is not seen.
 */

import { defineRule, type ESTree, type Node, type SourceCode, type TsVariable } from "../types.js";
import { contains, isFunction, parentOf, unwrapChain } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { stableConstInitializer } from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName, isUnshadowedGlobal, staticString } from "../utils/static-string.js";

const NAME = "prefer-abort-signal-any";
const SIGNAL_NAME = /signal$/iu;
const CHECKS: ReadonlySet<string> = new Set(["aborted", "throwIfAborted"]);

type FunctionNode = ESTree.ArrowFunctionExpression | ESTree.Function;

interface Forward {
  readonly node: ESTree.CallExpression;
  readonly owner: FunctionNode;
  readonly controller: string;
  readonly signal: string;
}

export default defineRule({
  meta: {
    type: "problem",
    docs: { description: "Combine abort signals with `AbortSignal.any` instead of forwarding the event.", url: docsUrl(NAME) },
    schema: [],
    messages: {
      forwarded:
        "If the signal was aborted before this line, this listener never runs and `{{controller}}` is not aborted. Pass `AbortSignal.any([{{controller}}.signal, {{signal}}])` to the work, and read `aborted` from that signal too. Leave out a signal that is undefined, because `any` throws on it.",
    },
  },
  createOnce(context) {
    let forwards: Forward[] = [];
    let checks: Node[] = [];
    return {
      before() {
        forwards = [];
        checks = [];
        const path = { filename: context.filename, cwd: context.cwd };
        return context.sourceCode.text.includes("AbortController") && !isTestFile(path) && !isGeneratedFile(path, context.sourceCode.text);
      },
      CallExpression(node) {
        const { callee } = node;
        if (callee.type !== "MemberExpression" || getPropertyName(callee) !== "addEventListener" || staticString(node.arguments[0]) !== "abort") return;
        const source = context.sourceCode;
        const controller = forwardTarget(node.arguments[1], source);
        const signal = unwrapChain(callee.object);
        const owner = controller === null ? null : signalOwner(signal, source);
        if (controller === null || owner === null) return;
        forwards.push({ node, owner, controller, signal: source.getText(signal).replaceAll(/\s*(\??\.)\s*/gu, "$1") });
      },
      MemberExpression(node) {
        if (CHECKS.has(getPropertyName(node) ?? "")) checks.push(node);
      },
      Property(node) {
        if (parentOf(node)?.type === "ObjectPattern" && getPropertyName(node) === "aborted") checks.push(node);
      },
      "Program:exit"() {
        for (const { node, owner, controller, signal } of forwards) {
          if (!checks.some((check) => contains(owner, check))) context.report({ node, messageId: "forwarded", data: { controller, signal } });
        }
      },
    };
  },
});

/** The local `new AbortController()` that a listener aborts and does nothing else with. */
function forwardTarget(listener: Node | undefined, source: SourceCode): string | null {
  if (listener === undefined || !isFunction(listener) || listener.body === null) return null;
  const { body } = listener;
  const only = body.type === "BlockStatement" ? body.body.length === 1 ? body.body[0] : undefined : body;
  const call = only?.type === "ExpressionStatement" ? unwrapChain(only.expression) : only;
  if (call?.type !== "CallExpression" || call.callee.type !== "MemberExpression" || getPropertyName(call.callee) !== "abort") return null;
  const controller = unwrapChain(call.callee.object);
  const made = controller.type === "Identifier" ? stableConstInitializer(source, controller)?.value : undefined;
  return controller.type === "Identifier" && made?.type === "NewExpression" && made.callee.type === "Identifier" &&
    made.callee.name === "AbortController" && isUnshadowedGlobal(source, made.callee) ? controller.name : null;
}

/** The function that receives the signal as a parameter, or as a property of one. */
function signalOwner(signal: Node, source: SourceCode): FunctionNode | null {
  const name = signal.type === "Identifier" ? signal.name : getPropertyName(signal);
  if (name === null || !SIGNAL_NAME.test(name)) return null;
  const seen = new Set<TsVariable>();
  let current = signal;
  for (;;) {
    const root = memberRoot(current);
    const variable = root === null ? null : findVariable(source.getScope(root), root.name);
    const definition = variable?.defs.length === 1 ? variable.defs[0] : undefined;
    if (variable === null || definition === undefined || seen.has(variable)) return null;
    seen.add(variable);
    if (definition.type === "Parameter") return isFunction(definition.node) ? definition.node : null;
    if (definition.type !== "Variable" || definition.node.type !== "VariableDeclarator" || definition.node.init === null) return null;
    current = definition.node.init;
  }
}

/** `request` in `request.signal`. A call makes a new value, so it has no root. */
function memberRoot(value: Node): (Node & { readonly name: string }) | null {
  let current = unwrapChain(value);
  while (current.type === "MemberExpression") current = unwrapChain(current.object);
  return current.type === "Identifier" ? current : null;
}
