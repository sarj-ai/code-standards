/** @fileoverview require-schema-for-server-action-input — validate a Server Action argument before destructuring it. */

import { defineRule, type Node, type SourceCode } from "../types.js";
import { parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { stableConstInitializer } from "../utils/stable-value-binding.js";
import { getPropertyName } from "../utils/static-string.js";

import { hasDirective, importBinding } from "./_import-binding.js";
import { inputFunctionExports } from "./_input-function-exports.js";
import { ZOD_PARSE_METHODS, ZOD_STANDALONE_PARSE_FUNCTIONS, zodFactory } from "./_zod-schema.js";

const NAME = "require-schema-for-server-action-input";

export default defineRule({
  meta: {
    type: "problem",
    docs: {
      description: "Validate a public Server Action argument with Zod before destructuring it.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      destructuredActionInput: "This Server Action destructures its argument before runtime validation. Accept the argument whole, parse it with a module-level Zod schema, and destructure the parsed value in the function body.",
      unparsedActionInput: "This Server Action uses its argument as an object key, a cookie name or a redirect target without runtime validation; any client can send any value. Parse it with a module-level Zod schema before that use.",
    },
  },
  createOnce(context) {
    return {
      before() {
        const file = { filename: context.filename, cwd: context.cwd };
        if (isTestFile(file) || isGeneratedFile(file, context.sourceCode.text) ||
          !hasDirective(context.sourceCode.ast, "use server")) return false;
        return undefined;
      },
      Program() {
        const actions = new Set(inputFunctionExports(context.sourceCode).map(({ fn }) => fn));
        for (const action of actions) {
          if (!action.async) continue;
          for (const parameter of action.params) {
            if (destructuresArgument(parameter)) context.report({ node: parameter, messageId: "destructuredActionInput" });
            else if (usedBeforeParse(action, parameter, context.sourceCode)) context.report({ node: parameter, messageId: "unparsedActionInput" });
          }
        }
      },
    };
  },
});

function destructuresArgument(parameter: Node): boolean {
  const target = parameter.type === "AssignmentPattern" ? parameter.left :
    parameter.type === "RestElement" ? parameter.argument : parameter;
  return target.type === "ObjectPattern" || target.type === "ArrayPattern";
}

const REDIRECTS: ReadonlySet<string> = new Set(["redirect", "permanentRedirect"]);

/** A positional parameter reaches an object index, a cookie name or a redirect, and no schema parses it. */
function usedBeforeParse(action: Node, parameter: Node, source: SourceCode): boolean {
  const identifier = parameter.type === "AssignmentPattern" ? parameter.left : parameter;
  if (identifier.type !== "Identifier") return false;
  const references = source.getDeclaredVariables(action).filter(({ name }) => name === identifier.name)
    .flatMap((variable) => variable.references.map(({ identifier: use }) => use));
  const uses = references.map((reference) => localUse(reference, source));
  return !uses.includes("parsed") && uses.includes("local");
}

/** Walk the expression around one reference: `parsed` inside a schema parse, `local` at an index, cookie name or redirect. */
function localUse(reference: Node, source: SourceCode): "parsed" | "local" | null {
  let node = reference;
  let found: "local" | null = null;
  for (let parent = parentOf(node); parent !== null; node = parent, parent = parentOf(node)) {
    if (parent.type === "MemberExpression" && parent.computed && parent.property === node) found = "local";
    else if (parent.type === "CallExpression" && parent.arguments.some((argument) => argument === node)) {
      const callee = unwrapExpression(parent.callee);
      if (isSchemaParseCall(callee, parent, node, source)) return "parsed";
      if (isRedirectCall(callee, source) || parent.arguments[0] === node && isCookieWrite(callee, source)) found = "local";
    } else if (!isExpressionStep(parent)) {
      return found;
    }
  }
  return found;
}

function isSchemaParseCall(callee: Node, call: Extract<Node, { type: "CallExpression" }>, argument: Node, source: SourceCode): boolean {
  if (callee.type === "MemberExpression" && ZOD_PARSE_METHODS.has(getPropertyName(callee) ?? "")) return true;
  const standalone = zodFactory(callee, source);
  return standalone !== null && ZOD_STANDALONE_PARSE_FUNCTIONS.has(standalone) && call.arguments[1] === argument;
}

function isExpressionStep(node: Node): boolean {
  return node.type.endsWith("Expression") && node.type !== "ArrowFunctionExpression" && node.type !== "FunctionExpression" ||
    node.type === "TemplateLiteral" || node.type === "Property" || node.type === "SpreadElement";
}

function isRedirectCall(callee: Node, source: SourceCode): boolean {
  if (callee.type === "Identifier") return REDIRECTS.has(callee.name);
  if (callee.type !== "MemberExpression") return false;
  const method = getPropertyName(callee);
  const object = unwrapExpression(callee.object);
  if (method === null || !REDIRECTS.has(method) || object.type !== "Identifier") return false;
  const binding = importBinding(source, object);
  return binding?.imported === "*" && binding.source === "next/navigation";
}

/** `store.set(name, …)` / `store.delete(name)` where the store is `cookies()` or a const bound to it. */
function isCookieWrite(callee: Node, source: SourceCode): boolean {
  if (callee.type !== "MemberExpression" || !["set", "delete"].includes(getPropertyName(callee) ?? "")) return false;
  let store = unwrapExpression(callee.object);
  if (store.type === "Identifier") store = unwrapExpression(stableConstInitializer(source, store)?.value ?? store);
  if (store.type === "AwaitExpression") store = unwrapExpression(store.argument);
  const factory = store.type === "CallExpression" ? unwrapExpression(store.callee) : null;
  if (factory === null) return false;
  if (factory.type === "Identifier") return factory.name === "cookies";
  if (factory.type !== "MemberExpression" || getPropertyName(factory) !== "cookies") return false;
  const object = unwrapExpression(factory.object);
  if (object.type !== "Identifier") return false;
  const binding = importBinding(source, object);
  return binding?.imported === "*" && binding.source === "next/headers";
}
