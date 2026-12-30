/**
 * @fileoverview no-form-get-values-in-render — report react-hook-form's `getValues()` called while a component or
 * hook renders.
 *
 * `getValues()` reads the form once and subscribes to nothing. React Compiler caches the call on the identity of
 * `getValues` or the form, which never changes, so the compiled component keeps showing the first read.
 */

import { defineRule, type ESTree, type Node, type SourceCode } from "../types.js";
import { parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { reactHook } from "../utils/react-prop-bindings.js";
import { enclosingFunction } from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName } from "../utils/static-string.js";
import { hasDirective } from "./_import-binding.js";

const NAME = "no-form-get-values-in-render";
const OPT_OUTS: ReadonlySet<string> = new Set(["use no memo", "use no forget"]);
const RENDER_NAME = /^(?:[A-Z]|use[A-Z0-9])/u;
// Both keep only the value of the first render, which is what a snapshot is for.
const FIRST_RENDER_HOOKS = ["useState", "useRef"] as const;
const COMPONENT_WRAPPERS: ReadonlySet<string> = new Set(["forwardRef", "memo"]);
// Their inline callbacks run while the caller renders.
const SYNCHRONOUS_ARRAY_METHODS: ReadonlySet<string> = new Set([
  "every", "filter", "find", "findLast", "flatMap", "map", "reduce", "some", "toSorted",
]);

type FunctionNode = ESTree.ArrowFunctionExpression | ESTree.Function;

export default defineRule({
  meta: {
    type: "problem",
    docs: {
      description: "Read react-hook-form values during render from `useWatch`, not `getValues()`.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      noFormGetValuesInRender:
        "`getValues()` subscribes to nothing, so React Compiler caches this read and the screen keeps the first value. Render the value `useWatch` returns, and keep `getValues()` for event handlers and effects.",
    },
  },
  createOnce(context) {
    return {
      before() {
        const source = context.sourceCode;
        const file = { filename: context.filename, cwd: context.cwd };
        return source.text.includes("getValues") && !isTestFile(file) && !isGeneratedFile(file, source.text) &&
          ![...OPT_OUTS].some((directive) => hasDirective(source.ast, directive)) && source.ast.body.some((statement) =>
            statement.type === "ImportDeclaration" && statement.source.value === "react-hook-form");
      },
      CallExpression(node: Node) {
        if (node.type !== "CallExpression") return;
        const source = context.sourceCode;
        if (!readsFormValues(source, unwrapExpression(node.callee)) || firstRenderOnly(source, node)) return;
        const owner = enclosingFunction(node);
        if (owner === null || !runsOnEveryRender(source, owner)) return;
        context.report({ node, messageId: "noFormGetValuesInRender" });
      },
    };
  },
});

/** `form.getValues`, `getValues`, or a name destructured from the `getValues` key. */
function readsFormValues(source: SourceCode, callee: Node): boolean {
  if (callee.type === "MemberExpression") return getPropertyName(callee) === "getValues";
  if (callee.type !== "Identifier") return false;
  const [name] = findVariable(source.getScope(callee), callee.name)?.identifiers ?? [];
  const property = name === undefined ? null : parentOf(name);
  return property?.type === "Property" && parentOf(property)?.type === "ObjectPattern"
    ? getPropertyName(property) === "getValues"
    : callee.name === "getValues";
}

/** The read feeds the initial value of `useState` or `useRef`, or the options of another `useForm`. */
function firstRenderOnly(source: SourceCode, read: Node): boolean {
  for (let node = parentOf(read); node !== null && !isFunction(node); node = parentOf(node)) {
    if (node.type !== "CallExpression") continue;
    const callee = unwrapExpression(node.callee);
    if (callee.type === "Identifier" && callee.name === "useForm" ||
      FIRST_RENDER_HOOKS.some((hook) => reactHook(source, callee, hook))) return true;
  }
  return false;
}

function isFunction(node: Node): boolean {
  return node.type === "ArrowFunctionExpression" || node.type === "FunctionExpression" || node.type === "FunctionDeclaration";
}

/**
 * A compiled component or hook body, or a callback that runs while one renders. A `useMemo` callback is stale
 * with or without the compiler, because `getValues` is the only dependency it can name.
 */
function runsOnEveryRender(source: SourceCode, owner: FunctionNode): boolean {
  const call = parentOf(owner);
  if (call?.type === "CallExpression" && call.arguments[0] === owner) {
    if (reactHook(source, call.callee, "useMemo")) return true;
    const method = unwrapExpression(call.callee).type === "MemberExpression" ? calleeName(call) : null;
    if (method !== null && SYNCHRONOUS_ARRAY_METHODS.has(method)) {
      const outer = enclosingFunction(call);
      return outer !== null && runsOnEveryRender(source, outer);
    }
  }
  const name = functionName(owner);
  return name !== null && RENDER_NAME.test(name) && !optsOut(owner);
}

function calleeName(call: ESTree.CallExpression): string | null {
  const callee = unwrapExpression(call.callee);
  if (callee.type === "Identifier") return callee.name;
  return callee.type === "MemberExpression" ? getPropertyName(callee) : null;
}

/** The name a function is declared under, also through `memo(...)` or `forwardRef(...)`. */
function functionName(owner: FunctionNode): string | null {
  if (owner.type !== "ArrowFunctionExpression" && owner.id !== null) return owner.id.name;
  const parent = parentOf(owner);
  const wrapped = parent?.type === "CallExpression" && parent.arguments[0] === owner &&
    COMPONENT_WRAPPERS.has(calleeName(parent) ?? "");
  const holder = wrapped ? parentOf(parent) : parent;
  return holder?.type === "VariableDeclarator" && holder.id.type === "Identifier" ? holder.id.name : null;
}

function optsOut(owner: FunctionNode): boolean {
  if (owner.body?.type !== "BlockStatement") return false;
  for (const statement of owner.body.body) {
    // Oxlint gives non-directive expression statements `directive: null`, TS-ESTree leaves it undefined.
    if (statement.type !== "ExpressionStatement" || statement.directive == null) return false;
    if (OPT_OUTS.has(statement.directive)) return true;
  }
  return false;
}
