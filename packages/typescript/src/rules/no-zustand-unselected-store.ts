/**
 * @fileoverview no-zustand-unselected-store — require a selector when calling Zustand store hooks.
 */

import { defineRule, type ESTree, type Node, type SourceCode } from "../types.js";
import { unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { findVariable } from "../utils/static-string.js";
import { importBinding, isImportedCall } from "./_import-binding.js";

const NAME = "no-zustand-unselected-store";
const ZUSTAND_MODULES: ReadonlySet<string> = new Set(["zustand", "zustand/traditional"]);
const ZUSTAND_CREATORS: ReadonlySet<string> = new Set(["create", "createWithEqualityFn"]);
const STORE_HOOK_NAME = /^use[A-Z]\w*Store$/u;
const STORE_MODULE_PATH = /(?:^|\/)stores?(?:\/|$)|[.-]store(?:\.[cm]?[jt]sx?)?$|Store(?:\.[cm]?[jt]sx?)?$/u;

type Identifier = Extract<Node, { type: "Identifier" }>;

function isZustandStoreHook(sourceCode: SourceCode, callee: Identifier): boolean {
  const variable = findVariable(sourceCode.getScope(callee), callee.name);
  const definition = variable?.defs[0];
  if (definition === undefined) return false;
  if (definition.node.type === "VariableDeclarator") {
    return isZustandStoreInit(sourceCode, definition.node.init);
  }
  const binding = importBinding(sourceCode, callee);
  if (binding === null || !isLocalSpecifier(binding.source) || !STORE_MODULE_PATH.test(binding.source)) {
    return false;
  }
  const exportedName = binding.imported === "default" ? callee.name : binding.imported;
  return STORE_HOOK_NAME.test(exportedName);
}

function isLocalSpecifier(source: string): boolean {
  return source.startsWith(".") || source.startsWith("/") || source.startsWith("@/") || source.startsWith("~");
}

function isZustandStoreInit(sourceCode: SourceCode, init: Node | null | undefined): boolean {
  if (init === null || init === undefined) return false;
  const value = unwrapExpression(init);
  if (value.type !== "CallExpression") return false;
  if (isImportedCall(sourceCode, value, ZUSTAND_CREATORS, ZUSTAND_MODULES)) return true;
  const inner = unwrapExpression(value.callee);
  return inner.type === "CallExpression" && isImportedCall(sourceCode, inner, ZUSTAND_CREATORS, ZUSTAND_MODULES);
}

function selectorReturnsFreshContainer(selector: Node): boolean {
  const unwrapped = unwrapExpression(selector);
  if (
    (unwrapped.type !== "ArrowFunctionExpression" && unwrapped.type !== "FunctionExpression") ||
    unwrapped.body === null
  ) {
    return false;
  }
  if (unwrapped.body.type !== "BlockStatement") {
    return isFreshContainerLiteral(unwrapped.body);
  }
  for (const statement of unwrapped.body.body) {
    if (statement.type === "ReturnStatement" && isFreshContainerLiteral(statement.argument)) {
      return true;
    }
  }
  return false;
}

function isFreshContainerLiteral(node: Node | null | undefined): boolean {
  if (node === null || node === undefined) return false;
  const unwrapped = unwrapExpression(node);
  return unwrapped.type === "ObjectExpression" || unwrapped.type === "ArrayExpression";
}

export default defineRule({
  meta: {
    type: "problem",
    docs: {
      description: "Require a selector argument when calling Zustand store hooks.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      noZustandUnselectedStore:
        "Calling Zustand store '{{name}}()' without a selector subscribes this component to the entire store and re-renders on every unrelated update. Pass an atomic selector like `{{name}}((state) => state.field)` or wrap multi-field picks with `useShallow`.",
      noZustandUnmemoizedSelector:
        "Zustand selector in '{{name}}(...)' returns a new object or array literal on every store snapshot, causing re-renders or infinite loops under React 19. Use atomic selectors or wrap the selector with `useShallow` from `zustand/react/shallow`.",
    },
  },
  createOnce(context) {
    let sourceCode: SourceCode;

    return {
      before() {
        sourceCode = context.sourceCode;
        const file = { filename: context.filename, cwd: context.cwd };
        return !(isTestFile(file) || isGeneratedFile(file, sourceCode.text));
      },
      CallExpression(node: ESTree.CallExpression) {
        if (node.arguments.length > 1) return;
        const callee = unwrapExpression(node.callee);
        if (callee.type !== "Identifier" || !isZustandStoreHook(sourceCode, callee)) return;
        const [selector] = node.arguments;
        if (selector === undefined) {
          context.report({ node, messageId: "noZustandUnselectedStore", data: { name: callee.name } });
          return;
        }
        if (selector.type !== "SpreadElement" && selectorReturnsFreshContainer(selector)) {
          context.report({ node: selector, messageId: "noZustandUnmemoizedSelector", data: { name: callee.name } });
        }
      },
    };
  },
});
