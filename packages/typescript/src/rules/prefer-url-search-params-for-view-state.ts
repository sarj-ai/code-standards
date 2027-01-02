/**
 * @fileoverview prefer-url-search-params-for-view-state — store shareable route tab, filter, sort, and pagination state in URL searchParams.
 */

import { defineRule, type ESTree, type Node, type SourceCode, type TsVariable } from "../types.js";
import { outerExpression, parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isStoryFile, isTestFile, scopedFilename } from "../utils/paths.js";
import { reactHook } from "../utils/react-prop-bindings.js";
import { enclosingFunction, localValue } from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName, isUnshadowedGlobal, staticPropertyName } from "../utils/static-string.js";
import { isImportedCall } from "./_import-binding.js";

const NAME = "prefer-url-search-params-for-view-state";
const ROUTE_OR_VIEW_PATH_RE =
  /(?:^|\/)(?:app|routes|pages)\/|(?:^|\/)[^/]*(?:page|view|table|tabs|list|dashboard|client|wrapper|filters)\.[cm]?[jt]sx?$/iu;
const UI_LIBRARY_RE = /(?:^|\/)components\/(?:ui|design-system)\//u;
const TAB_STATE_NAMES: ReadonlySet<string> = new Set(["activeTab", "currentTab", "selectedTab", "tab"]);
const PAGE_STATE_NAMES: ReadonlySet<string> = new Set(["page", "currentPage"]);
const FILTER_SUFFIX_RE = /^(?!(?:open|show|is|has|editing|draft|pending)[A-Z])[a-z][A-Za-z0-9]*Filter$/u;
const SHAREABLE_VIEW_STATE_NAMES: ReadonlySet<string> = new Set([
  ...TAB_STATE_NAMES,
  ...PAGE_STATE_NAMES,
  "filter",
  "activeCategory",
  "selectedCategory",
  "sortBy",
  "sortOrder",
  "sortDirection",
  "sortKey",
  "sortField",
  "sortCol",
  "sortColumn",
  "dateRange",
  "timeRange",
  "viewMode",
  "activeView",
  "selectedView",
  "pageIndex",
  "pageSize",
  "statusFilter",
  "typeFilter",
  "period",
]);

function isFilterStateName(name: string): boolean {
  return name === "filter" || FILTER_SUFFIX_RE.test(name);
}

function isShareableViewStateName(name: string): boolean {
  return SHAREABLE_VIEW_STATE_NAMES.has(name) || FILTER_SUFFIX_RE.test(name);
}

function resolveLocalValue(source: SourceCode, input: Node, seen: Set<Node> = new Set()): Node {
  let current = unwrapExpression(input);
  while (current.type === "Identifier" && current.name !== "undefined" && !seen.has(current)) {
    seen.add(current);
    const next = localValue(source, current);
    if (next === null) break;
    current = unwrapExpression(next);
  }
  return current;
}

function extractInitializerExpression(source: SourceCode, call: ESTree.CallExpression): Node | null {
  const firstArg = call.arguments[0];
  if (firstArg === undefined) return null;
  if (firstArg.type === "SpreadElement") return firstArg;
  const resolved = resolveLocalValue(source, firstArg);
  const lazy = unwrapLazyInitializer(resolved);
  return lazy !== null ? lazy.expression : resolved;
}

function unwrapLazyInitializer(input: Node): { readonly expression: Node | null } | null {
  const node = unwrapExpression(input);
  if ((node.type !== "ArrowFunctionExpression" && node.type !== "FunctionExpression") || node.params.length !== 0 || node.async || node.generator || node.body === null) {
    return null;
  }
  if (node.body.type !== "BlockStatement") return { expression: node.body };
  if (node.body.body.length !== 1) return null;
  const [statement] = node.body.body;
  return statement?.type === "ReturnStatement" ? { expression: statement.argument } : null;
}

function isNullOrUndefined(source: SourceCode, input: Node): boolean {
  const value = resolveLocalValue(source, input);
  return (value.type === "Literal" && value.raw === "null") || (value.type === "Identifier" && value.name === "undefined");
}

function isStaticOrEmptyInitializer(source: SourceCode, call: ESTree.CallExpression): boolean {
  const expression = extractInitializerExpression(source, call);
  if (expression === null) return true;
  if (expression.type === "SpreadElement") return false;
  return isStaticExpression(source, expression);
}

function isBooleanExpression(source: SourceCode, input: Node): boolean {
  const value = resolveLocalValue(source, input);
  if ((value.type === "Literal" && typeof value.value === "boolean") || (value.type === "UnaryExpression" && value.operator === "!")) {
    return true;
  }
  if (value.type === "CallExpression") {
    const callee = unwrapExpression(value.callee);
    if (callee.type === "Identifier" && callee.name === "Boolean") return true;
  }
  return false;
}

function isBooleanInitializer(source: SourceCode, call: ESTree.CallExpression): boolean {
  const expression = extractInitializerExpression(source, call);
  if (expression === null || (expression.type !== "SpreadElement" && isNullOrUndefined(source, expression))) {
    return hasBooleanTypeArgument(call);
  }
  if (expression.type === "SpreadElement") return false;
  return isBooleanExpression(source, expression);
}

function hasBooleanTypeArgument(call: ESTree.CallExpression): boolean {
  const firstTypeArg = call.typeArguments?.params[0];
  if (firstTypeArg === undefined) return false;
  const typeNode = firstTypeArg.type === "TSParenthesizedType" ? firstTypeArg.typeAnnotation : firstTypeArg;
  if (isBooleanTypeAtom(typeNode)) return true;
  if (typeNode.type !== "TSUnionType") return false;
  return typeNode.types.some(isBooleanTypeAtom) && typeNode.types.every((member) => isBooleanTypeAtom(member) || isNullableTypeAtom(member));
}

function isBooleanTypeAtom(node: Node): boolean {
  if (node.type === "TSParenthesizedType") return isBooleanTypeAtom(node.typeAnnotation);
  if (node.type === "TSBooleanKeyword") return true;
  return node.type === "TSLiteralType" && node.literal.type === "Literal" && typeof node.literal.value === "boolean";
}

function isNullableTypeAtom(node: Node): boolean {
  if (node.type === "TSParenthesizedType") return isNullableTypeAtom(node.typeAnnotation);
  return node.type === "TSNullKeyword" || node.type === "TSUndefinedKeyword";
}

/** A page number starts at a number; a page that starts empty holds loaded data, which a URL cannot carry. */
function startsEmpty(source: SourceCode, call: ESTree.CallExpression): boolean {
  const expression = extractInitializerExpression(source, call);
  if (expression === null) return true;
  if (expression.type === "SpreadElement") return false;
  return isNullOrUndefined(source, expression);
}

function isStaticExpression(source: SourceCode, input: Node, seen: Set<Node> = new Set()): boolean {
  const node = resolveLocalValue(source, input, seen);
  if (
    (node.type === "Literal" && !("regex" in node)) ||
    (node.type === "TemplateLiteral" && node.expressions.length === 0) ||
    (node.type === "Identifier" && node.name === "undefined")
  ) {
    return true;
  }
  if (node.type === "UnaryExpression" && (node.operator === "-" || node.operator === "+")) {
    return isStaticExpression(source, node.argument, seen);
  }
  return false;
}

function isReactUseStateCall(source: SourceCode, call: ESTree.CallExpression): boolean {
  if (reactHook(source, call.callee, "useState")) return true;
  const callee = unwrapExpression(call.callee);
  if (callee.type === "Identifier") {
    return callee.name === "useState" && isUnshadowedGlobal(source, callee);
  }
  if (callee.type === "MemberExpression" && !callee.optional && getPropertyName(callee) === "useState") {
    const object = unwrapExpression(callee.object);
    return object.type === "Identifier" && object.name === "React" && isUnshadowedGlobal(source, object);
  }
  return false;
}

type ComponentFunction = NonNullable<ReturnType<typeof enclosingFunction>>;

const LIST_RENDER_METHODS: ReadonlySet<string> = new Set(["map", "flatMap", "from"]);
const USE_FORM: ReadonlySet<string> = new Set(["useForm"]);
const REACT_HOOK_FORM: ReadonlySet<string> = new Set(["react-hook-form"]);
const USE_SEARCH_PARAMS: ReadonlySet<string> = new Set(["useSearchParams"]);
const URL_SEARCH_PARAMS_MODULES: ReadonlySet<string> = new Set(["next/navigation", "react-router", "react-router-dom"]);
const USE_SEARCH: ReadonlySet<string> = new Set(["useSearch"]);
const TANSTACK_ROUTER: ReadonlySet<string> = new Set(["@tanstack/react-router"]);
const TANSTACK_ROUTE_FACTORIES: ReadonlySet<string> = new Set(["getRouteApi", "createRoute", "createRootRoute"]);
const TANSTACK_CURRIED_ROUTE_FACTORIES: ReadonlySet<string> = new Set(["createFileRoute", "createLazyFileRoute", "createLazyRoute"]);

function isUrlSearchHookCall(source: SourceCode, call: ESTree.CallExpression): boolean {
  if (
    isImportedCall(source, call, USE_SEARCH_PARAMS, URL_SEARCH_PARAMS_MODULES) ||
    isImportedCall(source, call, USE_SEARCH, TANSTACK_ROUTER)
  ) {
    return true;
  }
  const callee = unwrapExpression(call.callee);
  return (
    callee.type === "MemberExpression" &&
    !callee.optional &&
    staticPropertyName(callee, source) === "useSearch" &&
    isTanStackRouteObject(source, callee.object)
  );
}

function isTanStackRouteObject(source: SourceCode, input: Node): boolean {
  const node = resolveLocalValue(source, input);
  if (node.type !== "CallExpression") return false;
  if (isImportedCall(source, node, TANSTACK_ROUTE_FACTORIES, TANSTACK_ROUTER)) return true;
  const inner = unwrapExpression(node.callee);
  return inner.type === "CallExpression" && isImportedCall(source, inner, TANSTACK_CURRIED_ROUTE_FACTORIES, TANSTACK_ROUTER);
}

/**
 * Whether this file renders the component once per list item, directly or through a parent component or hook.
 * Every instance would then share, and overwrite, the same URL parameter.
 */
function isRenderedPerListItem(component: ComponentFunction, source: SourceCode): boolean {
  const pending = [component];
  const seen = new Set<Node>(pending);
  for (let current = pending.pop(); current !== undefined; current = pending.pop()) {
    for (const reference of componentVariable(current, source)?.references ?? []) {
      if (isListRenderCallback(reference.identifier)) return true;
      if (!isRenderedOrCalled(reference.identifier)) continue;
      for (let owner = enclosingFunction(reference.identifier); owner !== null; owner = enclosingFunction(owner)) {
        if (isListRenderCallback(owner)) return true;
        if (seen.has(owner)) continue;
        seen.add(owner);
        pending.push(owner);
      }
    }
  }
  return false;
}

function isListRenderCallback(callback: Node): boolean {
  const argument = outerExpression(callback);
  const call = parentOf(argument);
  if (call?.type !== "CallExpression" || !call.arguments.some((candidate) => candidate === argument)) return false;
  const callee = unwrapExpression(call.callee);
  return callee.type === "MemberExpression" && LIST_RENDER_METHODS.has(getPropertyName(callee) ?? "");
}

function isRenderedOrCalled(identifier: Node): boolean {
  const parent = parentOf(identifier);
  return parent?.type === "JSXOpeningElement" || (parent?.type === "CallExpression" && parent.callee === identifier);
}

/** The binding of a component declared as a function or assigned to a variable, possibly through `memo` or `forwardRef`. */
function componentVariable(component: ComponentFunction, source: SourceCode): TsVariable | null {
  if (component.type === "FunctionDeclaration") return component.id === null ? null : findVariable(source.getScope(component), component.id.name);
  let value = outerExpression(component);
  let parent = parentOf(value);
  while (parent?.type === "CallExpression" && parent.arguments[0] === value) {
    value = outerExpression(parent);
    parent = parentOf(value);
  }
  if (parent?.type !== "VariableDeclarator" || parent.id.type !== "Identifier") return null;
  return findVariable(source.getScope(parent), parent.id.name);
}

/** Whether the state is read inside a `<form>` element, so its tabs are sections of that form. */
function isReadInsideForm(state: TsVariable | null): boolean {
  return state?.references.some((reference) => {
    for (let node = parentOf(reference.identifier); node !== null; node = parentOf(node)) {
      if (node.type === "JSXElement" && node.openingElement.name.type === "JSXIdentifier" && node.openingElement.name.name === "form") return true;
    }
    return false;
  }) ?? false;
}

export default defineRule({
  meta: {
    type: "suggestion",
    docs: {
      description: "Store shareable route filter, tab, sort, and pagination state in URL searchParams instead of ephemeral useState.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      preferUrlSearchParams:
        "View state `{{name}}` is stored in ephemeral `useState`, which resets on reload and cannot be deep-linked. Lift it to URL `searchParams` (`useSearchParams` / `useRouter` in Next.js or `validateSearch` / `useSearch` in TanStack Router).",
    },
  },
  createOnce(context) {
    const candidates: Extract<Node, { type: "Identifier" }>[] = [];
    const formOwners = new Set<Node | null>();
    let isRouteOrViewFile = false;
    let hasUrlSearchHook = false;

    /** Tabs that split one unsaved form are lost with its draft on reload, so a link cannot restore them. */
    function isDraftFormTab(state: Extract<Node, { type: "Identifier" }>): boolean {
      return TAB_STATE_NAMES.has(state.name) && formOwners.has(enclosingFunction(state)) &&
        isReadInsideForm(findVariable(context.sourceCode.getScope(state), state.name));
    }

    return {
      before() {
        candidates.length = 0;
        formOwners.clear();
        isRouteOrViewFile = false;
        hasUrlSearchHook = false;
        const file = { filename: context.filename, cwd: context.cwd };
        if (isTestFile(file) || isGeneratedFile(file, context.sourceCode.text) || isStoryFile(file)) return false;
        const normalized = scopedFilename(file);
        if (UI_LIBRARY_RE.test(normalized)) return false;
        const { text } = context.sourceCode;
        if (!text.includes("useState")) return false;
        isRouteOrViewFile = ROUTE_OR_VIEW_PATH_RE.test(normalized);
        return isRouteOrViewFile || text.includes("useSearchParams") || text.includes("useSearch");
      },
      CallExpression(node: ESTree.CallExpression) {
        if (isImportedCall(context.sourceCode, node, USE_FORM, REACT_HOOK_FORM)) formOwners.add(enclosingFunction(node));
        if (!isRouteOrViewFile && !hasUrlSearchHook && isUrlSearchHookCall(context.sourceCode, node)) {
          hasUrlSearchHook = true;
        }
      },
      VariableDeclarator(node: ESTree.VariableDeclarator) {
        if (node.init === null || node.id.type !== "ArrayPattern") return;
        const firstElement = node.id.elements[0];
        let stateId: Extract<Node, { type: "Identifier" }> | null = null;
        let stateDefault: Node | null = null;
        if (firstElement?.type === "Identifier") {
          stateId = firstElement;
        } else if (firstElement?.type === "AssignmentPattern" && firstElement.left.type === "Identifier") {
          stateId = firstElement.left;
          stateDefault = firstElement.right;
        }
        if (stateId === null || !isShareableViewStateName(stateId.name)) return;
        const init = unwrapExpression(node.init);
        if (
          init.type !== "CallExpression" ||
          !isReactUseStateCall(context.sourceCode, init) ||
          !isStaticOrEmptyInitializer(context.sourceCode, init) ||
          (stateDefault !== null && !isStaticExpression(context.sourceCode, stateDefault)) ||
          (PAGE_STATE_NAMES.has(stateId.name) && startsEmpty(context.sourceCode, init) &&
            (stateDefault === null || isNullOrUndefined(context.sourceCode, stateDefault))) ||
          (isFilterStateName(stateId.name) &&
            (isBooleanInitializer(context.sourceCode, init) ||
              (stateDefault !== null && isBooleanExpression(context.sourceCode, stateDefault))))
        ) {
          return;
        }
        candidates.push(stateId);
      },
      "Program:exit"() {
        if (!isRouteOrViewFile && !hasUrlSearchHook) return;
        for (const state of candidates) {
          const component = enclosingFunction(state);
          if (isDraftFormTab(state) || (component !== null && isRenderedPerListItem(component, context.sourceCode))) continue;
          context.report({ node: state, messageId: "preferUrlSearchParams", data: { name: state.name } });
        }
      },
    };
  },
});
