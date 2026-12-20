/**
 * @fileoverview require-hook-memo-justification — memoization needs a stated reason.
 *
 * `useMemo` and `useCallback` add dependency bookkeeping and stale-value risk. Precompute on
 * the server, or write down why the memo is needed (a profiling result, a referential-identity
 * dependency) in an adjacent comment block that matches the configured marker. A memo whose result is used
 * by identity (a dependency array, a context provider or component `value`, a callback ref, a `React.memo` child,
 * a custom hook's argument or return) needs no comment.
 */

import { defineRule, type ESTree, type Node, type SourceCode, type TsVariable } from "../types.js";
import { outerExpression, parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { findVariable, staticPropertyName } from "../utils/static-string.js";
import { isImportedCall } from "./_import-binding.js";

const NAME = "require-hook-memo-justification";
const HOOKS: ReadonlySet<string> = new Set(["useMemo", "useCallback"]);
const REACT_MODULES: ReadonlySet<string> = new Set(["react"]);
const MEMO_WRAPPERS: ReadonlySet<string> = new Set(["memo"]);
// Hooks that read an argument once or by value: identity does not matter to them.
const VALUE_HOOKS: ReadonlySet<string> = new Set(["useState", "useRef", "useReducer", "useMemo", "useCallback", "useId", "useDebugValue"]);
// A reason in words: a measurement, a referential-identity need, or a stated memo, stability or performance cost.
const DEFAULT_MARKER = String.raw`\b(?:profil\w*|referential\w*|reference[- ](?:equality|stability)|memo(?:i[sz]ed|i[sz]ation)?\b|expensive|perf\w*|stable\b|why\s*:)`;

type Options = readonly [{ marker?: string }];

function enclosingStatement(node: Node): Node {
  let current = node;
  for (let parent = parentOf(node); parent !== null; parent = parentOf(parent)) {
    current = parent;
    if (/(?:Statement|Declaration)$/u.test(parent.type)) break;
  }
  const exported = parentOf(current);
  return exported?.type === "ExportNamedDeclaration" ? exported : current;
}

function compile(pattern: string): RegExp {
  try {
    return new RegExp(pattern, "iu");
  } catch {
    return new RegExp(DEFAULT_MARKER, "iu");
  }
}

function functionOf(node: Node): Node | null {
  for (let parent = parentOf(node); parent !== null; parent = parentOf(parent)) {
    if (parent.type === "FunctionDeclaration" || parent.type === "FunctionExpression" || parent.type === "ArrowFunctionExpression") return parent;
  }
  return null;
}

/** The name a function is declared or assigned under. */
function functionName(fn: Node): string | null {
  if ((fn.type === "FunctionDeclaration" || fn.type === "FunctionExpression") && fn.id !== null) return fn.id.name;
  const parent = parentOf(fn);
  return parent?.type === "VariableDeclarator" && parent.id.type === "Identifier" ? parent.id.name : null;
}

/** Walk out of object and array literals, a conditional or a wrapper, toward what the value is used for. */
function usageRoot(node: Node): { readonly child: Node; readonly root: Node } {
  let child = outerExpression(node);
  for (let parent = parentOf(child); parent !== null; parent = parentOf(child)) {
    const transparent = parent.type === "Property" || parent.type === "ObjectExpression" || parent.type === "ArrayExpression" ||
      parent.type === "SpreadElement" || parent.type === "JSXExpressionContainer" || parent.type === "ConditionalExpression" ||
      parent.type === "LogicalExpression" || parent.type === "AwaitExpression" || (parent.type === "MemberExpression" && parent.object === child);
    if (!transparent) return { child, root: parent };
    child = parent;
  }
  return { child, root: child };
}

export default defineRule({
  meta: {
    defaultOptions: [{ marker: DEFAULT_MARKER }],
    type: "suggestion",
    docs: { description: "Require an adjacent justification comment on useMemo and useCallback.", url: docsUrl(NAME) },
    schema: [{
      type: "object",
      additionalProperties: false,
      properties: {
        marker: {
          description: "Regular expression, matched case-insensitively against an adjacent comment, that marks a justification.",
          type: "string",
          minLength: 1,
        },
      },
    }],
    messages: {
      requireMemoJustification: "`{{hook}}` needs a justification comment next to it (measured cost or reference equality), or remove it and compute the value directly or on the server.",
    },
  },
  createOnce(context) {
    let sourceCode: SourceCode;
    let marker: RegExp = compile(DEFAULT_MARKER);

    function justified(call: ESTree.CallExpression): boolean {
      const statement = enclosingStatement(call);
      const candidates = blockAbove(statement);
      const [first] = call.arguments;
      if (first !== undefined) candidates.push(...sourceCode.getCommentsBefore(first));
      const line = call.loc.start.line;
      candidates.push(...sourceCode.getAllComments().filter((comment) => comment.loc.start.line === line));
      return candidates.some((comment) => marker.test(comment.value));
    }

    /** Whether one use of the memoized value is a use that needs a stable identity. */
    function stableUse(use: Node): boolean {
      // A dependency array: `useEffect(fn, [value])`.
      const array = parentOf(outerExpression(use));
      if (array?.type === "ArrayExpression" && parentOf(array)?.type === "CallExpression") return true;
      const { child, root } = usageRoot(use);
      if (root.type === "JSXAttribute") {
        const opening = parentOf(root);
        if (opening?.type !== "JSXOpeningElement" || root.name.type !== "JSXIdentifier") return false;
        const prop = root.name.name;
        // A callback ref is detached and re-attached whenever its identity changes.
        if (prop === "ref" || /Ref$/u.test(prop)) return true;
        // A provider usually places every prop in its context value.
        return providerName(opening.name) || (prop === "value" && isComponentName(opening.name)) || isMemoComponent(opening.name);
      }
      // A custom hook may list its argument in a dependency array.
      if (root.type === "CallExpression" && root.arguments.some((argument) => argument === child) && customHookCall(root)) return true;
      if (root.type === "ReturnStatement" || root.type === "ArrowFunctionExpression") {
        const owner = root.type === "ReturnStatement" ? functionOf(root) : root;
        return owner !== null && /^use[A-Z0-9]/u.test(functionName(owner) ?? "");
      }
      return false;
    }

    function isMemoComponent(name: Node): boolean {
      if (name.type !== "JSXIdentifier") return false;
      const variable = findVariable(sourceCode.getScope(name), name.name);
      const definition = variable?.defs[0];
      const init = definition?.node.type === "VariableDeclarator" ? definition.node.init : null;
      if (init !== null && init !== undefined) {
        const value = unwrapExpression(init);
        if (value.type === "CallExpression" && isImportedCall(sourceCode, value, MEMO_WRAPPERS, REACT_MODULES)) return true;
      }
      return (variable?.references ?? []).some((reference) => {
        const call = parentOf(reference.identifier);
        return call?.type === "CallExpression" && call.arguments[0] === reference.identifier && isImportedCall(sourceCode, call, MEMO_WRAPPERS, REACT_MODULES);
      });
    }

    function customHookCall(call: ESTree.CallExpression): boolean {
      const callee = unwrapExpression(call.callee);
      const name = callee.type === "Identifier" ? callee.name : callee.type === "MemberExpression" ? (staticPropertyName(callee, sourceCode) ?? "") : "";
      return /^use[A-Z0-9]/u.test(name) && !VALUE_HOOKS.has(name);
    }

    function isComponentName(name: Node): boolean {
      return name.type === "JSXMemberExpression" || (name.type === "JSXIdentifier" && /^[A-Z]/u.test(name.name));
    }

    /** A custom provider component such as `ThemeProvider`; React's own `Ctx.Provider` reads only `value`. */
    function providerName(name: Node): boolean {
      return name.type === "JSXIdentifier" && /Provider$|Context$/u.test(name.name);
    }

    /** The memo result is needed by identity: used in a dependency array, a provider value, a memo child or a hook's return. */
    function identityUse(call: ESTree.CallExpression): boolean {
      if (stableUse(call)) return true;
      const holder = parentOf(outerExpression(call));
      if (holder?.type !== "VariableDeclarator" || holder.id.type !== "Identifier") return false;
      const variable: TsVariable | null = findVariable(context.sourceCode.getScope(call), holder.id.name);
      return (variable?.references ?? []).some((reference) => reference.identifier !== holder.id && stableUse(reference.identifier));
    }

    /** The comment block ending on the line above the statement; an `eslint-disable` line inside it does not break it. */
    function blockAbove(statement: Node): ESTree.Comment[] {
      const comments = sourceCode.getCommentsBefore(statement);
      const block: ESTree.Comment[] = [];
      let nextLine = statement.loc.start.line;
      for (const comment of comments.toReversed()) {
        if (comment.loc.end.line < nextLine - 1) break;
        block.push(comment);
        nextLine = comment.loc.start.line;
      }
      return block;
    }

    return {
      before() {
        sourceCode = context.sourceCode;
        const [options] = context.options as unknown as Options;
        marker = compile(options.marker ?? DEFAULT_MARKER);
        const file = { filename: context.filename, cwd: context.cwd };
        return !(isTestFile(file) || isGeneratedFile(file, sourceCode.text));
      },
      CallExpression(node: ESTree.CallExpression) {
        if (!isImportedCall(sourceCode, node, HOOKS, REACT_MODULES) || justified(node) || identityUse(node)) return;
        const callee = unwrapExpression(node.callee);
        const hook = callee.type === "MemberExpression" ? (staticPropertyName(callee, sourceCode) ?? sourceCode.getText(callee)) : sourceCode.getText(callee);
        context.report({ node, messageId: "requireMemoJustification", data: { hook } });
      },
    };
  },
});
