/**
 * @fileoverview no-zustand-unselected-store — require a selector when calling Zustand store hooks.
 */

import { defineRule, type ESTree, type Node, type SourceCode } from "../types.js";
import { forEachOwnAstChild, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { declaresPackage } from "../utils/is-frontend-source.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { findVariable } from "../utils/static-string.js";
import { importBinding, isImportedCall } from "./_import-binding.js";

const NAME = "no-zustand-unselected-store";
const ZUSTAND_MODULES: ReadonlySet<string> = new Set(["zustand", "zustand/traditional"]);
const ZUSTAND_PACKAGE: ReadonlySet<string> = new Set(["zustand"]);
const ZUSTAND_CREATORS: ReadonlySet<string> = new Set(["create", "createWithEqualityFn"]);
const ZUSTAND_USE_STORE_HOOKS: ReadonlySet<string> = new Set(["useStore", "useStoreWithEqualityFn"]);
const STORE_HOOK_NAME = /^use[A-Z]\w*Store$/u;
const STORE_MODULE_PATH = /(?:^|\/)stores?(?:\/|$)|[.-]store(?:\.[cm]?[jt]sx?)?$|Store(?:\.[cm]?[jt]sx?)?$/u;
const ALLOCATING_ARRAY_METHODS: ReadonlySet<string> = new Set([
  "concat",
  "filter",
  "flat",
  "flatMap",
  "map",
  "slice",
  "toReversed",
  "toSorted",
  "toSpliced",
]);
const ALLOCATING_OBJECT_METHODS: ReadonlySet<string> = new Set(["entries", "keys", "values"]);
const ALLOCATING_CONSTRUCTORS: ReadonlySet<string> = new Set(["Set", "Map", "Date", "URL", "URLSearchParams"]);

type Identifier = Extract<Node, { type: "Identifier" }>;

function isZustandStoreHook({ filename, sourceCode }: { readonly filename: string; readonly sourceCode: SourceCode }, callee: Identifier): boolean {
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
  return STORE_HOOK_NAME.test(exportedName) && declaresPackage(filename, ZUSTAND_PACKAGE);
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
    return isFreshContainerExpression(unwrapped.body);
  }
  return blockReturnsFreshContainer(unwrapped.body);
}

function blockReturnsFreshContainer(block: Node): boolean {
  let found = false;

  function visit(current: Node): boolean {
    if (
      current.type === "ArrowFunctionExpression" ||
      current.type === "FunctionExpression" ||
      current.type === "FunctionDeclaration"
    ) {
      return false;
    }
    if (current.type === "ReturnStatement") {
      if (isFreshContainerExpression(current.argument)) {
        found = true;
        return true;
      }
      return false;
    }
    return forEachOwnAstChild(current, visit, (key) => key !== "tokens" && key !== "comments");
  }

  forEachOwnAstChild(block, visit, (key) => key !== "tokens" && key !== "comments");
  return found;
}

function isFreshContainerExpression(node: Node | null | undefined): boolean {
  if (node === null || node === undefined) return false;
  const unwrapped = unwrapExpression(node);
  if (unwrapped.type === "ObjectExpression" || unwrapped.type === "ArrayExpression") return true;
  if (unwrapped.type === "ConditionalExpression") {
    return (
      isFreshContainerExpression(unwrapped.consequent) ||
      isFreshContainerExpression(unwrapped.alternate)
    );
  }
  if (unwrapped.type === "LogicalExpression") {
    return (
      isFreshContainerExpression(unwrapped.left) ||
      isFreshContainerExpression(unwrapped.right)
    );
  }
  if (unwrapped.type === "NewExpression") {
    const callee = unwrapExpression(unwrapped.callee);
    return callee.type === "Identifier" && ALLOCATING_CONSTRUCTORS.has(callee.name);
  }
  if (unwrapped.type === "CallExpression") {
    return isAllocatingContainerCall(unwrapped);
  }
  return false;
}

function isAllocatingContainerCall(call: ESTree.CallExpression): boolean {
  const callee = unwrapExpression(call.callee);
  if (callee.type !== "MemberExpression" || callee.computed || callee.property.type !== "Identifier") {
    return false;
  }
  const method = callee.property.name;
  const object = unwrapExpression(callee.object);
  if (object.type === "Identifier" && object.name === "Object") {
    if (ALLOCATING_OBJECT_METHODS.has(method)) return true;
    if (method === "assign") {
      const target = call.arguments[0];
      return target !== undefined && target.type !== "SpreadElement" && unwrapExpression(target).type === "ObjectExpression";
    }
    return false;
  }
  if (object.type === "Identifier" && object.name === "Array" && method === "from") {
    return true;
  }
  return ALLOCATING_ARRAY_METHODS.has(method);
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
        const callee = unwrapExpression(node.callee);
        if (callee.type !== "Identifier") return;

        if (isImportedCall(sourceCode, node, ZUSTAND_USE_STORE_HOOKS, ZUSTAND_MODULES)) {
          if (node.arguments.length === 1) {
            context.report({ node, messageId: "noZustandUnselectedStore", data: { name: callee.name } });
            return;
          }
          if (node.arguments.length === 2) {
            const selector = node.arguments[1];
            if (selector !== undefined && selector.type !== "SpreadElement" && selectorReturnsFreshContainer(selector)) {
              context.report({ node: selector, messageId: "noZustandUnmemoizedSelector", data: { name: callee.name } });
            }
          }
          return;
        }

        if (node.arguments.length > 1 || !isZustandStoreHook(context, callee)) return;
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
