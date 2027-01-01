/**
 * @fileoverview prefer-url-search-params-for-view-state — store shareable route tab, filter, sort, and pagination state in URL searchParams.
 */

import { defineRule, type ESTree, type Node, type SourceCode, type TsVariable } from "../types.js";
import { outerExpression, parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isStoryFile, isTestFile, scopedFilename } from "../utils/paths.js";
import { isUseStateCall } from "../utils/react-prop-bindings.js";
import { enclosingFunction } from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName } from "../utils/static-string.js";
import { isImportedCall } from "./_import-binding.js";

const NAME = "prefer-url-search-params-for-view-state";
const ROUTE_OR_VIEW_PATH_RE =
  /(?:^|\/)(?:app|routes|pages)\/|(?:^|\/)[^/]*(?:page|view|table|tabs|list|dashboard|client|wrapper|filters)\.[cm]?[jt]sx?$/iu;
const UI_LIBRARY_RE = /(?:^|\/)components\/(?:ui|design-system)\//u;
const TAB_STATE_NAMES: ReadonlySet<string> = new Set(["activeTab", "currentTab", "selectedTab", "tab"]);
const PAGE_STATE_NAMES: ReadonlySet<string> = new Set(["page", "currentPage"]);
const SHAREABLE_VIEW_STATE_NAMES: ReadonlySet<string> = new Set([
  ...TAB_STATE_NAMES,
  ...PAGE_STATE_NAMES,
  "sortBy",
  "sortOrder",
  "sortDirection",
  "pageIndex",
  "pageSize",
  "statusFilter",
  "typeFilter",
  "period",
]);

function isStaticOrEmptyInitializer(call: ESTree.CallExpression): boolean {
  const firstArg = call.arguments[0];
  if (firstArg === undefined) return true;
  if (firstArg.type === "SpreadElement") return false;
  return isStaticExpression(firstArg) || isStaticLazyInitializer(firstArg);
}

/** A page number starts at a number; a page that starts empty holds loaded data, which a URL cannot carry. */
function startsEmpty(call: ESTree.CallExpression): boolean {
  const [argument] = call.arguments;
  if (argument === undefined) return true;
  const value = unwrapExpression(argument);
  return (value.type === "Literal" && value.raw === "null") || (value.type === "Identifier" && value.name === "undefined");
}

function isStaticLazyInitializer(input: Node): boolean {
  const node = unwrapExpression(input);
  if ((node.type !== "ArrowFunctionExpression" && node.type !== "FunctionExpression") || node.params.length !== 0 || node.async || node.generator || node.body === null) {
    return false;
  }
  if (node.body.type !== "BlockStatement") return isStaticExpression(node.body);
  if (node.body.body.length !== 1) return false;
  const [statement] = node.body.body;
  return statement?.type === "ReturnStatement" && (statement.argument === null || isStaticExpression(statement.argument));
}

function isStaticExpression(input: Node): boolean {
  const node = unwrapExpression(input);
  if (
    node.type === "Literal" ||
    (node.type === "TemplateLiteral" && node.expressions.length === 0) ||
    (node.type === "Identifier" && node.name === "undefined")
  ) {
    return true;
  }
  if (node.type === "UnaryExpression" && (node.operator === "-" || node.operator === "+")) {
    return isStaticExpression(node.argument);
  }
  return false;
}

type ComponentFunction = NonNullable<ReturnType<typeof enclosingFunction>>;

const LIST_RENDER_METHODS: ReadonlySet<string> = new Set(["map", "flatMap", "from"]);
const USE_FORM: ReadonlySet<string> = new Set(["useForm"]);
const REACT_HOOK_FORM: ReadonlySet<string> = new Set(["react-hook-form"]);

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

    /** Tabs that split one unsaved form are lost with its draft on reload, so a link cannot restore them. */
    function isDraftFormTab(state: Extract<Node, { type: "Identifier" }>): boolean {
      return TAB_STATE_NAMES.has(state.name) && formOwners.has(enclosingFunction(state)) &&
        isReadInsideForm(findVariable(context.sourceCode.getScope(state), state.name));
    }

    return {
      before() {
        candidates.length = 0;
        formOwners.clear();
        const file = { filename: context.filename, cwd: context.cwd };
        if (isTestFile(file) || isGeneratedFile(file, context.sourceCode.text) || isStoryFile(file)) return false;
        const normalized = scopedFilename(file);
        if (UI_LIBRARY_RE.test(normalized) || !ROUTE_OR_VIEW_PATH_RE.test(normalized)) return false;
        return context.sourceCode.text.includes("useState");
      },
      CallExpression(node: ESTree.CallExpression) {
        if (isImportedCall(context.sourceCode, node, USE_FORM, REACT_HOOK_FORM)) formOwners.add(enclosingFunction(node));
      },
      VariableDeclarator(node: ESTree.VariableDeclarator) {
        if (node.init === null || node.id.type !== "ArrayPattern") return;
        const stateId = node.id.elements[0];
        if (stateId?.type !== "Identifier" || !SHAREABLE_VIEW_STATE_NAMES.has(stateId.name)) return;
        const init = unwrapExpression(node.init);
        if (init.type !== "CallExpression" || !isUseStateCall(init) || !isStaticOrEmptyInitializer(init) || (PAGE_STATE_NAMES.has(stateId.name) && startsEmpty(init))) return;
        candidates.push(stateId);
      },
      "Program:exit"() {
        for (const state of candidates) {
          const component = enclosingFunction(state);
          if (isDraftFormTab(state) || (component !== null && isRenderedPerListItem(component, context.sourceCode))) continue;
          context.report({ node: state, messageId: "preferUrlSearchParams", data: { name: state.name } });
        }
      },
    };
  },
});
