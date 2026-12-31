/**
 * @fileoverview no-stale-search-params-in-timer — a delayed callback keeps the search params of the render that created it.
 *
 * A callback handed to `setTimeout`, `setInterval` or a debounce helper closes over the component-scope
 * `useSearchParams()` binding of one render. By the time it fires the URL may have
 * changed, and writing a URL built from the old value drops newer filters.
 */

import { defineRule, type ESTree, type Node, type SourceCode, type TsVariable } from "../types.js";
import { forEachOwnAstChild, parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { findVariable, getPropertyName } from "../utils/static-string.js";
import { isImportedCall } from "./_import-binding.js";

const NAME = "no-stale-search-params-in-timer";
const NAVIGATION_MODULES: ReadonlySet<string> = new Set(["next/navigation"]);
const SEARCH_PARAMS_HOOKS: ReadonlySet<string> = new Set(["useSearchParams"]);
const REARMING_HOOKS: ReadonlySet<string> = new Set(["useEffect", "useLayoutEffect", "useMemo", "useCallback"]);
const REACT_MODULES: ReadonlySet<string> = new Set(["react"]);
const GLOBAL_RECEIVERS: ReadonlySet<string> = new Set(["window", "globalThis", "self"]);
const HELPER_RECEIVERS: ReadonlySet<string> = new Set(["_", "lodash"]);
const DEFAULT_DEBOUNCERS = ["debounce", "throttle"] as const;

type Options = readonly [{ debounceFunctions?: readonly string[] }];
type Callback = ESTree.ArrowFunctionExpression | ESTree.Function;

function asCallback(node: Node): Callback | null {
  return node.type === "ArrowFunctionExpression" || node.type === "FunctionExpression" || node.type === "FunctionDeclaration" ? node : null;
}

export default defineRule({
  meta: {
    defaultOptions: [{ debounceFunctions: [...DEFAULT_DEBOUNCERS] }],
    type: "problem",
    docs: { description: "Do not read a render's search params binding inside a timer or debounce callback, where it may be stale.", url: docsUrl(NAME) },
    schema: [{
      type: "object",
      additionalProperties: false,
      properties: {
        debounceFunctions: {
          description: "Names of debounce or throttle helpers whose first argument runs later.",
          type: "array",
          items: { type: "string", minLength: 1 },
          uniqueItems: true,
        },
      },
    }],
    messages: {
      noStaleSearchParamsInTimer: "`{{name}}` holds the search params of the render that created this delayed callback, so it can be stale when the callback runs. Read the live value (for example `new URLSearchParams(window.location.search)`) inside the callback.",
    },
  },
  createOnce(context) {
    let sourceCode: SourceCode;
    let debouncers: ReadonlySet<string> = new Set();

    function isSearchParamsBinding(variable: TsVariable): boolean {
      const definition = variable.defs.length === 1 ? variable.defs[0] : undefined;
      if (definition?.node.type !== "VariableDeclarator" || definition.node.id.type !== "Identifier" || definition.node.init === null) return false;
      const init = unwrapExpression(definition.node.init);
      return init.type === "CallExpression" && isImportedCall(sourceCode, init, SEARCH_PARAMS_HOOKS, NAVIGATION_MODULES);
    }

    function isDelayedCall(node: ESTree.CallExpression): boolean {
      const callee = unwrapExpression(node.callee);
      if (callee.type === "Identifier") {
        if (callee.name !== "setTimeout" && callee.name !== "setInterval") return debouncers.has(callee.name);
        const variable = findVariable(sourceCode.getScope(callee), callee.name);
        return variable === null || variable.defs.length === 0;
      }
      if (callee.type !== "MemberExpression") return false;
      const receiver = unwrapExpression(callee.object);
      const name = getPropertyName(callee);
      if (receiver.type !== "Identifier" || name === null) return false;
      if (GLOBAL_RECEIVERS.has(receiver.name)) return name === "setTimeout" || name === "setInterval";
      return HELPER_RECEIVERS.has(receiver.name) && debouncers.has(name);
    }

    function resolveCallback(argument: Node): Callback | null {
      const value = unwrapExpression(argument);
      const direct = asCallback(value);
      if (direct !== null) return direct;
      if (value.type !== "Identifier") return null;
      const variable = findVariable(sourceCode.getScope(value), value.name);
      const definition = variable?.defs.length === 1 ? variable.defs[0] : undefined;
      if (definition?.type === "FunctionName" && definition.node.type === "FunctionDeclaration") return definition.node;
      if (definition?.node.type !== "VariableDeclarator" || definition.node.init === null) return null;
      return asCallback(unwrapExpression(definition.node.init));
    }

    function readsVariable(node: Node, variable: TsVariable): boolean {
      return readsVariableWithin(node, variable, 0);
    }

    /** Reads the binding directly, or through a local value derived from it (`const q = sp.get('q')`). */
    function readsVariableWithin(node: Node, variable: TsVariable, depth: number): boolean {
      if (node.type === "Identifier") {
        const resolved = findVariable(sourceCode.getScope(node), node.name);
        if (resolved === variable) return true;
        const definition = depth < 3 && resolved?.defs.length === 1 ? resolved.defs[0] : undefined;
        const init = definition?.node.type === "VariableDeclarator" ? definition.node.init : null;
        return init != null && readsVariableWithin(init, variable, depth + 1);
      }
      return forEachOwnAstChild(node, (child) => readsVariableWithin(child, variable, depth));
    }

    /** A hook that lists the binding (or a value derived from it) as a dependency re-runs, and so re-creates its timer, when the params change. */
    function effectRearms(call: Node, variable: TsVariable): boolean {
      for (let ancestor = parentOf(call); ancestor !== null; ancestor = parentOf(ancestor)) {
        if (ancestor.type !== "CallExpression" || !isImportedCall(sourceCode, ancestor, REARMING_HOOKS, REACT_MODULES)) continue;
        const dependencies = ancestor.arguments[1];
        if (dependencies?.type !== "ArrayExpression") continue;
        const listed = dependencies.elements.some((element) => element !== null && readsVariable(element, variable));
        if (listed) return true;
      }
      return false;
    }

    return {
      before() {
        sourceCode = context.sourceCode;
        const [options] = context.options as unknown as Options;
        debouncers = new Set(options.debounceFunctions ?? DEFAULT_DEBOUNCERS);
        const file = { filename: context.filename, cwd: context.cwd };
        return !(isTestFile(file) || isGeneratedFile(file, sourceCode.text));
      },
      CallExpression(node: ESTree.CallExpression) {
        const [first] = node.arguments;
        if (first === undefined || !isDelayedCall(node)) return;
        const callback = resolveCallback(first);
        if (callback === null) return;
        const reported = new Set<TsVariable>();
        for (const reference of sourceCode.getScope(callback).through) {
          const variable = reference.resolved as TsVariable | null;
          if (variable === null || reported.has(variable) || !isSearchParamsBinding(variable)) continue;
          reported.add(variable);
          if (effectRearms(node, variable)) continue;
          context.report({ node: reference.identifier, messageId: "noStaleSearchParamsInTimer", data: { name: variable.name } });
        }
      },
    };
  },
});
