/**
 * @fileoverview require-hook-memo-justification — memoization needs a stated reason.
 *
 * `useMemo` and `useCallback` add dependency bookkeeping and stale-value risk. Precompute on
 * the server, or write down why the memo is needed (a profiling result, a referential-identity
 * dependency) in an adjacent comment block that matches the configured marker. A memo whose result is used
 * by identity (a dependency array, a context provider or component `value`, a callback ref, a `React.memo` child,
 * a custom hook's argument or return) needs no comment.
 */

import type { FixFn } from "@oxlint/plugins";

import { defineRule, type ESTree, type Node, type SourceCode, type TsVariable } from "../types.js";
import { outerExpression, parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { isConstDeclaration, stableConstInitializer } from "../utils/stable-value-binding.js";
import { findVariable, staticPropertyName } from "../utils/static-string.js";
import { hasIdentifierNamed } from "../utils/unused-private-binding.js";
import { isImportedCall } from "./_import-binding.js";

const NAME = "require-hook-memo-justification";
const HOOKS: ReadonlySet<string> = new Set(["useMemo", "useCallback"]);
const CALLBACK_HOOKS: ReadonlySet<string> = new Set(["useCallback"]);
const REF_HOOKS: ReadonlySet<string> = new Set(["useRef"]);
const SECOND_ARG_DEPENDENCY_HOOKS: ReadonlySet<string> = new Set([
  "useEffect",
  "useLayoutEffect",
  "useInsertionEffect",
  "useMemo",
  "useCallback",
]);
const THIRD_ARG_DEPENDENCY_HOOKS: ReadonlySet<string> = new Set(["useImperativeHandle"]);
const REACT_MODULES: ReadonlySet<string> = new Set(["react"]);
const MEMO_WRAPPERS: ReadonlySet<string> = new Set(["memo"]);
// Hooks that read an argument once or by value: identity does not matter to them.
const NON_DEPENDENCY_VALUE_HOOKS: ReadonlySet<string> = new Set([
  "useState",
  "useRef",
  "useReducer",
  "useId",
  "useDebugValue",
  "useEffectEvent",
  "useActionState",
]);
const NON_CUSTOM_HOOKS: ReadonlySet<string> = new Set([
  ...NON_DEPENDENCY_VALUE_HOOKS,
  ...SECOND_ARG_DEPENDENCY_HOOKS,
  ...THIRD_ARG_DEPENDENCY_HOOKS,
]);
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
    const transparent = (parent.type === "Property" && parent.value === child) || parent.type === "ObjectExpression" || parent.type === "ArrayExpression" ||
      parent.type === "SpreadElement" || parent.type === "JSXExpressionContainer" || (parent.type === "ConditionalExpression" && parent.test !== child) ||
      parent.type === "LogicalExpression" || parent.type === "AwaitExpression" || (parent.type === "MemberExpression" && parent.object === child);
    if (!transparent) return { child, root: parent };
    child = outerExpression(parent);
  }
  return { child, root: child };
}

function refGetterFix(source: SourceCode, call: ESTree.CallExpression): FixFn | undefined {
  if (call.optional || call.typeArguments != null || call.arguments.length !== 2 || !plainHookCallee(call.callee) ||
    !isImportedCall(source, call, CALLBACK_HOOKS, REACT_MODULES)) return undefined;
  const [getter, deps] = call.arguments;
  if (getter?.type !== "ArrowFunctionExpression" || getter.async || getter.params.length !== 0 ||
    deps?.type !== "ArrayExpression" || deps.elements.length !== 0) return undefined;
  const body = getter.body;
  if (body.type !== "MemberExpression" || body.computed || body.optional || body.property.type !== "Identifier" ||
    body.property.name !== "current" || body.object.type !== "Identifier") return undefined;

  const holder = parentOf(call);
  if (holder?.type !== "VariableDeclarator" || holder.init !== call || holder.id.type !== "Identifier") return undefined;
  const statement = parentOf(holder);
  if (statement === null || !isConstDeclaration(statement)) return undefined;
  const block = parentOf(statement);
  const owner = functionOf(call);
  if (block?.type !== "BlockStatement" || parentOf(block) !== owner) return undefined;
  const ref = stableConstInitializer(source, body.object);
  const refDeclaration = ref === null ? null : parentOf(ref.declaration);
  if (ref?.value.type !== "CallExpression" || refDeclaration === null ||
    parentOf(refDeclaration) !== block || !isImportedCall(source, ref.value, REF_HOOKS, REACT_MODULES)) return undefined;

  const variable = findVariable(source.getScope(holder.id), holder.id.name);
  if (variable?.defs.length !== 1 || variable.defs[0]?.node !== holder || !variable.references.every(({ identifier }) => {
    if (identifier === holder.id) return true;
    const callee = outerExpression(identifier);
    const use = parentOf(callee);
    return use?.type === "CallExpression" && use.callee === callee;
  }) || source.getCommentsInside(call).length > 0 || hasIdentifierNamed(source, "eval") ||
    !keepsReactImport(source, call)) return undefined;
  return fixer => fixer.replaceText(call, source.getText(getter));
}

/** A type assertion or a computed access may change the call's type or evaluation. */
function plainHookCallee(callee: Node): boolean {
  return callee.type === "Identifier" ||
    (callee.type === "MemberExpression" && callee.object.type === "Identifier" && !callee.computed && !callee.optional);
}

/** Leave a React import only when a separate use will survive every getter rewrite. */
function keepsReactImport(source: SourceCode, node: ESTree.CallExpression): boolean {
  const callee = unwrapExpression(node.callee);
  const binding = callee.type === "MemberExpression" ? unwrapExpression(callee.object) : callee;
  if (binding.type !== "Identifier") return false;
  const imported = findVariable(source.getScope(binding), binding.name);
  return imported?.references.some(({ identifier }) => {
    if (identifier === binding) return false;
    const expression = outerExpression(identifier);
    const member = parentOf(expression);
    const use = member?.type === "MemberExpression" && member.object === expression ? outerExpression(member) : expression;
    const consumer = parentOf(use);
    if (consumer?.type !== "CallExpression" || consumer.callee !== use ||
      !isImportedCall(source, consumer, CALLBACK_HOOKS, REACT_MODULES)) return true;
    const deps = consumer.arguments[1];
    return deps?.type !== "ArrayExpression" || deps.elements.length !== 0;
  }) === true;
}

export default defineRule({
  meta: {
    defaultOptions: [{ marker: DEFAULT_MARKER }],
    type: "suggestion",
    fixable: "code",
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
      if (root.type === "CallExpression" && root.arguments.some((argument) => argument === child)) return callTracksIdentity(root, child);
      if (root.type === "ReturnStatement" || root.type === "ArrowFunctionExpression") {
        const owner = root.type === "ReturnStatement" ? functionOf(root) : root;
        return owner !== null && /^use[A-Z0-9]/u.test(functionName(owner) ?? "");
      }
      return false;
    }

    function callTracksIdentity(call: ESTree.CallExpression, arg: Node): boolean {
      if (isImportedCall(sourceCode, call, NON_DEPENDENCY_VALUE_HOOKS, REACT_MODULES)) return false;
      if (isDependencyArray(call, arg)) return true;
      if (isImportedCall(sourceCode, call, NON_CUSTOM_HOOKS, REACT_MODULES)) return false;
      return customHookCall(call);
    }

    function isDependencyArray(call: ESTree.CallExpression, arg: Node): boolean {
      if (unwrapExpression(arg).type !== "ArrayExpression") return false;
      const name = hookCallName(call);
      if (call.arguments[1] === arg && (SECOND_ARG_DEPENDENCY_HOOKS.has(name) || isImportedCall(sourceCode, call, SECOND_ARG_DEPENDENCY_HOOKS, REACT_MODULES))) {
        return true;
      }
      return call.arguments[2] === arg && (THIRD_ARG_DEPENDENCY_HOOKS.has(name) || isImportedCall(sourceCode, call, THIRD_ARG_DEPENDENCY_HOOKS, REACT_MODULES));
    }

    function isMemoComponent(name: Node): boolean {
      if (name.type !== "JSXIdentifier") return false;
      const variable = findVariable(sourceCode.getScope(name), name.name);
      const definition = variable?.defs[0];
      const init = definition?.node.type === "VariableDeclarator" ? definition.node.init : null;
      if (init != null) {
        const value = unwrapExpression(init);
        if (value.type === "CallExpression" && isImportedCall(sourceCode, value, MEMO_WRAPPERS, REACT_MODULES)) return true;
      }
      return (variable?.references ?? []).some((reference) => {
        const call = parentOf(reference.identifier);
        return call?.type === "CallExpression" && call.arguments[0] === reference.identifier && isImportedCall(sourceCode, call, MEMO_WRAPPERS, REACT_MODULES);
      });
    }

    function customHookCall(call: ESTree.CallExpression): boolean {
      const name = hookCallName(call);
      return /^use[A-Z0-9]/u.test(name) && !NON_CUSTOM_HOOKS.has(name);
    }

    function hookCallName(call: ESTree.CallExpression): string {
      const callee = unwrapExpression(call.callee);
      if (callee.type === "Identifier") return callee.name;
      if (callee.type === "MemberExpression") return staticPropertyName(callee, sourceCode) ?? "";
      return "";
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
        const fix = refGetterFix(sourceCode, node);
        const report = { node, messageId: "requireMemoJustification", data: { hook } };
        context.report(fix === undefined ? report : { ...report, fix });
      },
    };
  },
});
