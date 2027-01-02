/** @fileoverview no-browser-iterator-helper — disallow iterator helper methods and global Iterator calls in browser-executed code. */

import {
  type Context,
  defineRule,
  type ESTree,
  type Identifier,
  type Node,
  type SourceCode,
  type TsDefinition,
  tsReference,
  type TsVariable,
} from "../types.js";
import { outerExpression, parentOf, unconditionallyTerminates, unwrapChain, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { FRONTEND_PACKAGES, nearestPackageDependencies } from "../utils/is-frontend-source.js";
import { isGeneratedFile, isScriptFile, isTestFile, scopedFilename } from "../utils/paths.js";
import { sameTokens } from "../utils/same-tokens.js";
import { findVariable, getPropertyName, isUnshadowedGlobal, staticString } from "../utils/static-string.js";

const NAME = "no-browser-iterator-helper";

const ITERATOR_HELPER_METHODS: ReadonlySet<string> = new Set([
  "toArray",
  "map",
  "filter",
  "flatMap",
  "take",
  "drop",
  "some",
  "every",
  "find",
  "forEach",
  "reduce",
]);

const SHORT_CIRCUIT_HELPER_METHODS: ReadonlySet<string> = new Set([
  "some",
  "every",
  "find",
  "forEach",
  "take",
  "drop",
]);

const FUNCTION_INVOKE_METHODS: ReadonlySet<string> = new Set(["call", "apply", "bind"]);
const GLOBAL_THIS_NAMES: ReadonlySet<string> = new Set(["globalThis", "window", "self"]);
const ZERO_ARG_PRODUCER_METHODS: ReadonlySet<string> = new Set(["values", "keys", "entries"]);
const BUILTIN_ITERABLE_CTORS: ReadonlySet<string> = new Set([
  "Map",
  "Set",
  "Array",
  "URLSearchParams",
  "FormData",
  "Headers",
]);
const NON_ITERATOR_RETURN_TYPE_REFS: ReadonlySet<string> = new Set([
  "Array",
  "ReadonlyArray",
  "Promise",
]);

const NON_ITERATOR_STATIC_RECEIVERS: ReadonlySet<string> = new Set([
  "Object",
  "Reflect",
  "Math",
  "JSON",
  "Intl",
  "Atomics",
  "console",
  "process",
  "Promise",
  "Number",
  "String",
  "Boolean",
  "Symbol",
  "BigInt",
  "Error",
  "Date",
  "RegExp",
  "Array",
  "Map",
  "Set",
  "WeakMap",
  "WeakSet",
  "Proxy",
  "Function",
]);

const REACT_CLIENT_HOOKS: ReadonlySet<string> = new Set([
  "useState",
  "useEffect",
  "useLayoutEffect",
  "useReducer",
  "useRef",
  "useContext",
  "useActionState",
  "useEffectEvent",
  "useSyncExternalStore",
  "useTransition",
  "useOptimistic",
  "useDeferredValue",
  "useImperativeHandle",
  "useInsertionEffect",
]);

const REACT_DOM_CLIENT_HOOKS: ReadonlySet<string> = new Set(["useFormStatus"]);

const NEXT_NAV_CLIENT_HOOKS: ReadonlySet<string> = new Set([
  "useRouter",
  "usePathname",
  "useSearchParams",
  "useParams",
  "useSelectedLayoutSegment",
  "useSelectedLayoutSegments",
]);

const BROWSER_ONLY_IMPORT_RE =
  /^(?:react-hook-form|framer-motion|motion\/react|@tanstack\/react-query)(?:\/|$)/u;

const DOM_GLOBALS: ReadonlySet<string> = new Set([
  "window",
  "document",
  "localStorage",
  "sessionStorage",
  "navigator",
]);
const SERVER_BRANCH_GLOBALS: ReadonlySet<string> = new Set(["window", "document"]);

const BROWSER_UI_PACKAGES: ReadonlySet<string> = new Set([
  "react-dom",
  "vue",
  "svelte",
  "preact",
  "solid-js",
  "@angular/core",
]);

const FULLSTACK_OR_SERVER_PACKAGES: ReadonlySet<string> = new Set([
  "next",
  "@sveltejs/kit",
  "astro",
  "@remix-run/node",
  "@react-router/node",
  "nuxt",
  "wrangler",
  "@cloudflare/workers-types",
  "@cloudflare/vite-plugin",
  "@cloudflare/containers",
  "hono",
  "express",
  "fastify",
  "koa",
  "@nestjs/core",
]);

const SERVER_ONLY_IMPORT_RE =
  /^(?:node:|cloudflare:|bun:|server-only$|next\/headers$|next\/server$)/u;
const SERVER_PATH_IMPORT_RE = /(?:^|\/)server\//u;
const MAY_HAVE_PRODUCER_RE =
  /\b(?:Iterator|values|keys|entries|matchAll|iterator)\b|function\s*\*|\*\s*(?:[A-Za-z_$][\w$]*\s*[<(]|\[)/u;
const MAY_HAVE_HELPER_RE =
  /\b(?:Iterator|toArray|map|filter|flatMap|take|drop|some|every|find|forEach|reduce)\b/u;
const MAY_HAVE_DOM_GLOBAL_RE =
  /\b(?:window|document|localStorage|sessionStorage|navigator|globalThis|self)\b/u;
const TESTING_PATH_RE = /(?:^|\/)testing\//iu;
const NON_BROWSER_PATH_RE = /(?:^|\/)(?:workers?|tools|chathost|server|api|scripts|testing|e2e)\//iu;
const CLIENT_DIR_RE = /(?:^|\/)(?:components|hooks|client)\//iu;
const COMPONENTS_DIR_RE = /(?:^|\/)components\//iu;
const PUBLIC_BROWSER_FILE_RE = /(?:^|\/)public\/.+\.(?:m?js|ts)$/iu;
const MINIFIED_FILE_RE = /\.min\.m?js$/iu;
const CONFIG_FILE_RE = /(?:^|\/)[^/]+\.config\.[cm]?[jt]sx?$/iu;
const PASCAL_CASE_RE = /^[A-Z]/u;

type NamespaceSpecifier = ESTree.ImportDefaultSpecifier | ESTree.ImportNamespaceSpecifier;
type HelperMessageId = "toArray" | "shortCircuit" | "flatMap" | "transform";
type GlobalStaticMethod = "from" | "concat";
type MethodKind = "generator" | "non-generator" | "none";
type LocalClass = ESTree.Class;
type ThisOwner =
  | { readonly kind: "class"; readonly cls: LocalClass; readonly isStatic: boolean }
  | { readonly kind: "object"; readonly obj: ESTree.ObjectExpression };

interface DirectiveInfo {
  readonly useClient: boolean;
  readonly useServer: boolean;
}

interface ImportScan {
  readonly hasServerImport: boolean;
  readonly hasServerPathImport: boolean;
  readonly hasBrowserImport: boolean;
  readonly reactNamespaces: readonly NamespaceSpecifier[];
  readonly reactDomNamespaces: readonly NamespaceSpecifier[];
}

interface DestructuredSource {
  readonly source: ESTree.Expression;
  readonly propName: string;
}

interface IteratorGuardSpec {
  readonly requireMember?: string;
  readonly receiver?: Node;
  readonly method?: string;
}

export default defineRule({
  meta: {
    type: "problem",
    docs: {
      description:
        "Disallow ES2025 Iterator Helper methods and global `Iterator` calls in browser-executed code.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      toArray:
        "Iterator helper '.toArray()' is not supported in Safari 18.0-18.3 and throws a TypeError in client code. Spread into an array ('[...iter]') or use 'Array.from(iter)' instead.",
      shortCircuit:
        "Iterator helper '.{{method}}()' is not supported in Safari 18.0-18.3 and throws a TypeError in client code. Use a 'for...of' loop (with an early exit or counter) to preserve short-circuiting, or materialize small finite iterables with '[...iter]' before searching or slicing.",
      flatMap:
        "Iterator helper '.flatMap()' is not supported in Safari 18.0-18.3 and throws a TypeError in client code. 'Array.prototype.flatMap()' only flattens arrays, not arbitrary iterables or Sets; iterate with 'for...of' or spread inner iterables inside '[...iter].flatMap(...)'.",
      transform:
        "Iterator helper '.{{method}}()' is not supported in Safari 18.0-18.3 and throws a TypeError in client code. Materialize the iterator with '[...iter]' or 'Array.from(iter)' before calling '.{{method}}()', or iterate with 'for...of'.",
      iteratorFrom:
        "'Iterator.from()' is not supported in Safari 18.0-18.3 and throws in client code. Use 'Array.from(iterable)' or '[...iterable]' for iterables, or drive plain iterators with a '.next()' loop.",
      iteratorConcat:
        "'Iterator.concat()' (Iterator Sequencing) is not supported in Safari 18.x and throws in client code. Combine finite iterables with '[...a, ...b]' or iterate each source sequentially with 'for...of'.",
      iteratorConstructor:
        "`new Iterator()` throws at runtime in browsers (`ReferenceError` in Safari 18.0-18.3 where `Iterator` is undefined, `TypeError` in newer engines because `Iterator` is abstract). Use a generator function or an object implementing `[Symbol.iterator]()` instead.",
      iteratorExtends:
        "Extending global 'Iterator' is not supported in Safari 18.0-18.3 and throws ReferenceError in client code. Implement a plain iterable with '[Symbol.iterator]()' or use a generator function instead.",
    },
  },
  createOnce(context) {
    let sourceCode: SourceCode;
    let fileHasIterator = false;

    function reportClassExtends(node: ESTree.Class): void {
      if (!fileHasIterator || node.superClass === null) return;
      if (
        isGlobalIteratorRef(node.superClass, sourceCode, new Set()) &&
        !isInsideServerOnlyBranch(node, sourceCode) &&
        !isIteratorFeatureGuarded(node, sourceCode)
      ) {
        context.report({ node: node.superClass, messageId: "iteratorExtends" });
      }
    }

    return {
      before() {
        const file = { filename: context.filename, cwd: context.cwd };
        const normalized = scopedFilename(file);
        if (isTestFile(file) || TESTING_PATH_RE.test(normalized)) return false;
        sourceCode = context.sourceCode;
        const text = sourceCode.text;
        if (!MAY_HAVE_PRODUCER_RE.test(text) || !MAY_HAVE_HELPER_RE.test(text) || isGeneratedFile(file, text)) {
          return false;
        }
        fileHasIterator = text.includes("Iterator");
        return isBrowserExecutedFile(context.filename, context.cwd, normalized, sourceCode);
      },
      CallExpression(node: ESTree.CallExpression) {
        checkCallExpression(node, sourceCode, context, fileHasIterator);
      },
      NewExpression(node: ESTree.NewExpression) {
        if (
          fileHasIterator &&
          isGlobalIteratorRef(node.callee, sourceCode, new Set()) &&
          !isInsideServerOnlyBranch(node, sourceCode)
        ) {
          context.report({ node, messageId: "iteratorConstructor" });
        }
      },
      ClassDeclaration: reportClassExtends,
      ClassExpression: reportClassExtends,
    };
  },
});

function checkCallExpression(
  node: ESTree.CallExpression,
  sourceCode: SourceCode,
  context: Context,
  fileHasIterator: boolean,
): void {
  const callee = unwrapChain(node.callee);
  if (callee.type === "Identifier") {
    if (fileHasIterator) {
      reportStaticIteratorMethod(node, resolveGlobalIteratorStatic(callee, sourceCode, new Set()), sourceCode, context);
    }
    return;
  }
  if (callee.type !== "MemberExpression" || (fileHasIterator && reportGlobalIteratorMemberCall(node, callee, sourceCode, context))) {
    return;
  }
  const method = getPropertyName(callee);
  if (
    !node.optional &&
    method !== null &&
    ITERATOR_HELPER_METHODS.has(method) &&
    isUnreportedIteratorProducer(callee.object, sourceCode, new Set()) &&
    !isInsideServerOnlyBranch(node, sourceCode) &&
    !isIteratorFeatureGuarded(node, sourceCode, { receiver: callee.object, method })
  ) {
    context.report({ node, messageId: helperMessageId(method), data: { method } });
  }
}

function reportGlobalIteratorMemberCall(
  node: ESTree.CallExpression,
  callee: ESTree.MemberExpression,
  sourceCode: SourceCode,
  context: Context,
): boolean {
  if (reportReflectIteratorCall(node, callee, sourceCode, context)) return true;
  const protoMethod = iteratorPrototypeHelperMethod(callee, sourceCode);
  if (protoMethod !== null) {
    if (!isInsideServerOnlyBranch(node, sourceCode) && !isIteratorFeatureGuarded(node, sourceCode)) {
      context.report({ node, messageId: helperMessageId(protoMethod), data: { method: protoMethod } });
    }
    return true;
  }
  const method = getPropertyName(callee);
  if ((method === "from" || method === "concat") && isGlobalIteratorRef(callee.object, sourceCode, new Set())) {
    reportStaticIteratorMethod(node, method, sourceCode, context);
    return true;
  }
  return false;
}

function reportStaticIteratorMethod(
  node: Node,
  method: GlobalStaticMethod | null,
  sourceCode: SourceCode,
  context: Context,
): void {
  if (
    method === null ||
    isInsideServerOnlyBranch(node, sourceCode) ||
    isIteratorFeatureGuarded(node, sourceCode, method === "concat" ? { requireMember: "concat" } : undefined)
  ) {
    return;
  }
  context.report({
    node,
    messageId: method === "from" ? "iteratorFrom" : "iteratorConcat",
  });
}

function reportReflectIteratorCall(
  node: ESTree.CallExpression,
  callee: ESTree.MemberExpression,
  sourceCode: SourceCode,
  context: Context,
): boolean {
  if (!isGlobalReflectRef(callee.object, sourceCode)) {
    return false;
  }
  const method = getPropertyName(callee);
  const [target] = node.arguments;
  if (target === undefined || target.type === "SpreadElement") return false;
  if (method === "construct" && isGlobalIteratorRef(target, sourceCode, new Set())) {
    if (!isInsideServerOnlyBranch(node, sourceCode)) {
      context.report({ node, messageId: "iteratorConstructor" });
    }
    return true;
  }
  if (method !== "apply") return false;
  const protoMethod = resolveIteratorPrototypeHelper(target, sourceCode, new Set());
  if (protoMethod !== null) {
    if (!isInsideServerOnlyBranch(node, sourceCode) && !isIteratorFeatureGuarded(node, sourceCode)) {
      context.report({ node, messageId: helperMessageId(protoMethod), data: { method: protoMethod } });
    }
    return true;
  }
  const staticMethod = resolveGlobalIteratorStatic(target, sourceCode, new Set());
  if (staticMethod !== null) {
    reportStaticIteratorMethod(node, staticMethod, sourceCode, context);
    return true;
  }
  return false;
}

function isGlobalReflectRef(node: Node, sourceCode: SourceCode): boolean {
  const expr = unwrapChain(node);
  if (expr.type === "Identifier") {
    return expr.name === "Reflect" && isUnshadowedValueGlobal(sourceCode, expr);
  }
  if (expr.type === "MemberExpression") {
    return getPropertyName(expr) === "Reflect" && isGlobalThisRef(expr.object, sourceCode);
  }
  return false;
}

function isBrowserExecutedFile(
  filename: string,
  cwd: string,
  normalized: string,
  sourceCode: SourceCode,
): boolean {
  if (sourceCode.text.startsWith("#!")) return false;
  const directives = scanDirectives(sourceCode.ast);
  if (directives.useServer) return false;

  const imports = scanImports(sourceCode.ast);
  if (imports.hasServerImport) return false;
  if (directives.useClient) return true;

  if (NON_BROWSER_PATH_RE.test(normalized) || CONFIG_FILE_RE.test(normalized)) return false;
  if (PUBLIC_BROWSER_FILE_RE.test(normalized) && !MINIFIED_FILE_RE.test(normalized)) return true;

  const file = { filename, cwd };
  if (isScriptFile(file)) return false;

  if (
    imports.hasBrowserImport ||
    usesNamespaceHook(sourceCode, imports.reactNamespaces, REACT_CLIENT_HOOKS) ||
    usesNamespaceHook(sourceCode, imports.reactDomNamespaces, REACT_DOM_CLIENT_HOOKS) ||
    referencesUnshadowedDomGlobal(sourceCode)
  ) {
    return true;
  }

  const deps = nearestPackageDependencies(filename);
  const inClientDir =
    CLIENT_DIR_RE.test(normalized) &&
    hasAnyDependency(deps, FRONTEND_PACKAGES) &&
    !(COMPONENTS_DIR_RE.test(normalized) && (imports.hasServerPathImport || exportsAsyncComponent(sourceCode.ast)));
  return inClientDir || (hasAnyDependency(deps, BROWSER_UI_PACKAGES) && !hasAnyDependency(deps, FULLSTACK_OR_SERVER_PACKAGES));
}

function hasAnyDependency(deps: ReadonlySet<string>, target: ReadonlySet<string>): boolean {
  for (const name of target) {
    if (deps.has(name)) return true;
  }
  return false;
}

function scanDirectives(program: ESTree.Program): DirectiveInfo {
  let useClient = false;
  let useServer = false;
  for (const statement of program.body) {
    if (statement.type !== "ExpressionStatement") break;
    const directive =
      typeof statement.directive === "string"
        ? statement.directive
        : statement.expression.type === "Literal" && typeof statement.expression.value === "string"
          ? statement.expression.value
          : null;
    if (directive === null) break;
    if (directive === "use client") useClient = true;
    else if (directive === "use server") useServer = true;
  }
  return { useClient, useServer };
}

function scanImports(program: ESTree.Program): ImportScan {
  let hasBrowserImport = false;
  let hasServerPathImport = false;
  const reactNamespaces: NamespaceSpecifier[] = [];
  const reactDomNamespaces: NamespaceSpecifier[] = [];

  for (const statement of program.body) {
    if (statement.type !== "ImportDeclaration" || isTypeOnlyImport(statement)) continue;
    const source = statement.source.value;
    if (SERVER_ONLY_IMPORT_RE.test(source)) {
      return { hasServerImport: true, hasServerPathImport, hasBrowserImport: false, reactNamespaces, reactDomNamespaces };
    }
    if (SERVER_PATH_IMPORT_RE.test(source)) {
      hasServerPathImport = true;
      continue;
    }
    if (BROWSER_ONLY_IMPORT_RE.test(source)) {
      hasBrowserImport = true;
      continue;
    }
    const hooks = hookSetForSource(source);
    if (hooks !== null && collectHookImport(statement, hooks, reactNamespaces, reactDomNamespaces)) {
      hasBrowserImport = true;
    }
  }
  return { hasServerImport: false, hasServerPathImport, hasBrowserImport, reactNamespaces, reactDomNamespaces };
}

function collectHookImport(
  statement: ESTree.ImportDeclaration,
  hooks: ReadonlySet<string>,
  reactNamespaces: NamespaceSpecifier[],
  reactDomNamespaces: NamespaceSpecifier[],
): boolean {
  const source = statement.source.value;
  let matched = false;
  for (const specifier of statement.specifiers) {
    if (specifier.type === "ImportSpecifier") {
      if (specifier.importKind !== "type" && hooks.has(importedName(specifier))) {
        matched = true;
      }
      continue;
    }
    if (source === "react") reactNamespaces.push(specifier);
    else if (source === "react-dom") reactDomNamespaces.push(specifier);
  }
  return matched;
}

function importedName(specifier: ESTree.ImportSpecifier): string {
  return specifier.imported.type === "Identifier"
    ? specifier.imported.name
    : String(specifier.imported.value);
}

function isTypeOnlyImport(statement: ESTree.ImportDeclaration): boolean {
  if (statement.importKind === "type") return true;
  return (
    statement.specifiers.length > 0 &&
    statement.specifiers.every(
      (specifier) => specifier.type === "ImportSpecifier" && specifier.importKind === "type",
    )
  );
}

function hookSetForSource(source: string): ReadonlySet<string> | null {
  switch (source) {
    case "react":
      return REACT_CLIENT_HOOKS;
    case "react-dom":
      return REACT_DOM_CLIENT_HOOKS;
    case "next/navigation":
      return NEXT_NAV_CLIENT_HOOKS;
    default:
      return null;
  }
}

function usesNamespaceHook(
  sourceCode: SourceCode,
  specifiers: readonly NamespaceSpecifier[],
  hooks: ReadonlySet<string>,
): boolean {
  for (const specifier of specifiers) {
    const variable = findVariable(sourceCode.getScope(specifier.local), specifier.local.name);
    if (variable === null) continue;
    for (const reference of variable.references) {
      if (referenceUsesHook(reference.identifier, hooks)) return true;
    }
  }
  return false;
}

function referenceUsesHook(identifier: Node, hooks: ReadonlySet<string>): boolean {
  const parent = parentOf(identifier);
  if (parent?.type === "MemberExpression" && parent.object === identifier) {
    const property = getPropertyName(parent);
    return property !== null && hooks.has(property);
  }
  const outer = outerExpression(identifier);
  const declarator = parentOf(outer);
  if (
    declarator?.type === "VariableDeclarator" &&
    declarator.init === outer &&
    declarator.id.type === "ObjectPattern"
  ) {
    return declarator.id.properties.some((prop) => {
      if (prop.type !== "Property") return false;
      const key = getPropertyName(prop);
      return key !== null && hooks.has(key);
    });
  }
  return false;
}

function referencesUnshadowedDomGlobal(sourceCode: SourceCode): boolean {
  if (!MAY_HAVE_DOM_GLOBAL_RE.test(sourceCode.text)) return false;
  const through = sourceCode.scopeManager.globalScope?.through ?? [];
  for (const rawReference of through) {
    const reference = tsReference(rawReference);
    if (reference.isTypeReference) continue;
    const id = reference.identifier;
    if (
      (DOM_GLOBALS.has(id.name) && !isTypeofOperand(id)) ||
      (GLOBAL_THIS_NAMES.has(id.name) && isGlobalDomPropertyAccess(id))
    ) {
      return true;
    }
  }
  return false;
}

function isGlobalDomPropertyAccess(id: Node): boolean {
  const parent = parentOf(id);
  if (parent?.type !== "MemberExpression" || parent.object !== id) return false;
  const prop = getPropertyName(parent);
  return prop !== null && DOM_GLOBALS.has(prop) && !isTypeofOperand(parent);
}

function isTypeofOperand(node: Node): boolean {
  let current = outerExpression(node);
  let parent = parentOf(current);
  while (parent?.type === "ChainExpression" && parent.expression === current) {
    current = outerExpression(parent);
    parent = parentOf(current);
  }
  return parent?.type === "UnaryExpression" && parent.operator === "typeof" && parent.argument === current;
}

function exportsAsyncComponent(program: ESTree.Program): boolean {
  const asyncPascalNames = collectAsyncPascalFunctions(program);
  for (const statement of program.body) {
    if (statement.type === "ExportDefaultDeclaration") {
      if (isAsyncDefaultExport(statement.declaration, asyncPascalNames)) return true;
      continue;
    }
    if (statement.type !== "ExportNamedDeclaration") continue;
    if (
      (statement.declaration !== null && isAsyncPascalDeclaration(statement.declaration)) ||
      statement.specifiers.some((spec) => spec.local.type === "Identifier" && asyncPascalNames.has(spec.local.name))
    ) {
      return true;
    }
  }
  return false;
}

function collectAsyncPascalFunctions(program: ESTree.Program): Set<string> {
  const names = new Set<string>();
  for (const statement of program.body) {
    if (statement.type === "FunctionDeclaration" && statement.async && statement.id !== null && PASCAL_CASE_RE.test(statement.id.name)) {
      names.add(statement.id.name);
    } else if (statement.type === "VariableDeclaration") {
      for (const decl of statement.declarations) {
        if (decl.id.type === "Identifier" && PASCAL_CASE_RE.test(decl.id.name) && decl.init !== null && isAsyncFunctionExpr(decl.init)) {
          names.add(decl.id.name);
        }
      }
    }
  }
  return names;
}

function isAsyncDefaultExport(declaration: Node, asyncPascalNames: ReadonlySet<string>): boolean {
  if (declaration.type === "FunctionDeclaration") {
    return declaration.async && (declaration.id === null || PASCAL_CASE_RE.test(declaration.id.name));
  }
  if (declaration.type === "Identifier") return asyncPascalNames.has(declaration.name);
  return isAsyncFunctionExpr(declaration);
}

function isAsyncPascalDeclaration(declaration: Node): boolean {
  if (declaration.type === "FunctionDeclaration") {
    return declaration.async && declaration.id !== null && PASCAL_CASE_RE.test(declaration.id.name);
  }
  if (declaration.type === "VariableDeclaration") {
    return declaration.declarations.some(
      (decl) => decl.id.type === "Identifier" && PASCAL_CASE_RE.test(decl.id.name) && decl.init !== null && isAsyncFunctionExpr(decl.init),
    );
  }
  return false;
}

function isAsyncFunctionExpr(node: Node): boolean {
  const expr = unwrapExpression(node);
  return (expr.type === "ArrowFunctionExpression" || expr.type === "FunctionExpression") && expr.async;
}

function isInsideServerOnlyBranch(node: Node, sourceCode: SourceCode): boolean {
  const predicate = (test: Node, truthy: boolean) => isServerOnlyCondition(test, sourceCode, truthy);
  let current: Node = node;
  for (let parent = parentOf(current); parent !== null; current = parent, parent = parentOf(current)) {
    if (
      branchMatchesCondition(parent, current, predicate) ||
      ((parent.type === "BlockStatement" || parent.type === "Program") &&
        precedingEarlyExitGuarantees(parent, current, predicate))
    ) {
      return true;
    }
  }
  return false;
}

function isServerOnlyCondition(node: Node, sourceCode: SourceCode, whenTruthy: boolean): boolean {
  const expr = unwrapExpression(node);
  if (expr.type === "UnaryExpression" && expr.operator === "!") {
    return isServerOnlyCondition(expr.argument, sourceCode, !whenTruthy);
  }
  if (expr.type === "LogicalExpression") {
    if (expr.operator === "&&" && whenTruthy) {
      return isServerOnlyCondition(expr.left, sourceCode, true) || isServerOnlyCondition(expr.right, sourceCode, true);
    }
    if (expr.operator === "||" && !whenTruthy) {
      return isServerOnlyCondition(expr.left, sourceCode, false) || isServerOnlyCondition(expr.right, sourceCode, false);
    }
    return false;
  }
  if (expr.type !== "BinaryExpression") return false;
  const equality = equalityKind(expr.operator);
  if (equality === null) return false;
  const pair = typeofComparisonPair(expr.left, expr.right);
  if (pair === null || pair.literal !== "undefined") return false;
  return isServerBranchGlobal(pair.target, sourceCode) && (equality === "eq") === whenTruthy;
}

function isServerBranchGlobal(node: Node, sourceCode: SourceCode): boolean {
  const expr = unwrapChain(node);
  if (expr.type === "Identifier") {
    return SERVER_BRANCH_GLOBALS.has(expr.name) && isUnshadowedValueGlobal(sourceCode, expr);
  }
  if (expr.type === "MemberExpression") {
    const prop = getPropertyName(expr);
    return prop !== null && SERVER_BRANCH_GLOBALS.has(prop) && isGlobalThisRef(expr.object, sourceCode);
  }
  return false;
}

function isIteratorFeatureGuarded(
  node: Node,
  sourceCode: SourceCode,
  guard?: IteratorGuardSpec,
): boolean {
  const predicate = (test: Node, truthy: boolean) => isIteratorAvailableCondition(test, sourceCode, truthy, guard);
  let current: Node = node;
  for (let parent = parentOf(current); parent !== null; current = parent, parent = parentOf(current)) {
    if (
      branchMatchesCondition(parent, current, predicate) ||
      ((parent.type === "BlockStatement" || parent.type === "Program") &&
        precedingEarlyExitGuarantees(parent, current, predicate))
    ) {
      return true;
    }
  }
  return false;
}

function isIteratorAvailableCondition(
  node: Node,
  sourceCode: SourceCode,
  whenTruthy: boolean,
  guard?: IteratorGuardSpec,
): boolean {
  const expr = unwrapChain(node);
  if (expr.type === "UnaryExpression" && expr.operator === "!") {
    return isIteratorAvailableCondition(expr.argument, sourceCode, !whenTruthy, guard);
  }
  if (expr.type === "LogicalExpression") {
    if (expr.operator === "&&" && whenTruthy) {
      return (
        isIteratorAvailableCondition(expr.left, sourceCode, true, guard) ||
        isIteratorAvailableCondition(expr.right, sourceCode, true, guard)
      );
    }
    if (expr.operator === "||" && !whenTruthy) {
      return (
        isIteratorAvailableCondition(expr.left, sourceCode, false, guard) ||
        isIteratorAvailableCondition(expr.right, sourceCode, false, guard)
      );
    }
    return false;
  }
  if (expr.type === "BinaryExpression") {
    return binaryChecksIteratorAvailability(expr, sourceCode, whenTruthy, guard);
  }
  return whenTruthy && isIteratorGuardTarget(expr, sourceCode, guard);
}

function binaryChecksIteratorAvailability(
  expr: Extract<Node, { type: "BinaryExpression" }>,
  sourceCode: SourceCode,
  whenTruthy: boolean,
  guard?: IteratorGuardSpec,
): boolean {
  if (expr.operator === "in" && whenTruthy) {
    return inChecksIteratorAvailability(expr, sourceCode, guard);
  }
  const equality = equalityKind(expr.operator);
  if (equality === null) return false;
  const pair = typeofComparisonPair(expr.left, expr.right);
  if (pair === null || !isIteratorGuardTarget(pair.target, sourceCode, guard)) return false;
  if (pair.literal === "undefined") return (equality === "eq") !== whenTruthy;
  if (pair.literal === "function" || pair.literal === "object") return (equality === "eq") === whenTruthy;
  return false;
}

function inChecksIteratorAvailability(
  expr: Extract<Node, { type: "BinaryExpression" }>,
  sourceCode: SourceCode,
  guard?: IteratorGuardSpec,
): boolean {
  const key = staticString(expr.left);
  if (guard?.requireMember !== undefined) {
    return key === guard.requireMember && isGlobalIteratorRef(expr.right, sourceCode, new Set());
  }
  if (
    guard?.receiver !== undefined &&
    guard.method !== undefined &&
    key === guard.method &&
    sameTokens(unwrapChain(expr.right), unwrapChain(guard.receiver), sourceCode)
  ) {
    return true;
  }
  return (
    isGlobalIteratorRef(expr.right, sourceCode, new Set()) ||
    isGlobalIteratorPrototypeRef(expr.right, sourceCode, new Set()) ||
    (key === "Iterator" && isGlobalThisRef(expr.right, sourceCode))
  );
}

function isIteratorGuardTarget(
  node: Node,
  sourceCode: SourceCode,
  guard?: IteratorGuardSpec,
): boolean {
  const expr = unwrapChain(node);
  if (guard?.requireMember !== undefined) {
    return (
      expr.type === "MemberExpression" &&
      getPropertyName(expr) === guard.requireMember &&
      isGlobalIteratorRef(expr.object, sourceCode, new Set())
    );
  }
  if (
    (guard?.receiver !== undefined &&
      guard.method !== undefined &&
      expr.type === "MemberExpression" &&
      getPropertyName(expr) === guard.method &&
      sameTokens(unwrapChain(expr.object), unwrapChain(guard.receiver), sourceCode)) ||
    isGlobalIteratorRef(expr, sourceCode, new Set())
  ) {
    return true;
  }
  if (expr.type === "MemberExpression") {
    return isIteratorGuardTarget(expr.object, sourceCode);
  }
  return false;
}

function precedingEarlyExitGuarantees(
  block: ESTree.BlockStatement | ESTree.Program,
  statement: Node,
  predicate: (test: Node, whenTruthy: boolean) => boolean,
): boolean {
  for (const sibling of block.body) {
    if (sibling === statement) return false;
    if (sibling.type !== "IfStatement") continue;
    if (
      (unconditionallyTerminates(sibling.consequent) && predicate(sibling.test, false)) ||
      (sibling.alternate !== null && unconditionallyTerminates(sibling.alternate) && predicate(sibling.test, true))
    ) {
      return true;
    }
  }
  return false;
}

function branchMatchesCondition(
  parent: Node,
  child: Node,
  predicate: (test: Node, whenTruthy: boolean) => boolean,
): boolean {
  if (parent.type === "IfStatement" || parent.type === "ConditionalExpression") {
    if (parent.consequent === child) return predicate(parent.test, true);
    if (parent.alternate === child) return predicate(parent.test, false);
    return false;
  }
  if (parent.type === "LogicalExpression" && parent.right === child) {
    if (parent.operator === "&&") return predicate(parent.left, true);
    if (parent.operator === "||") return predicate(parent.left, false);
  }
  return false;
}

function equalityKind(operator: ESTree.BinaryExpression["operator"]): "eq" | "neq" | null {
  switch (operator) {
    case "===":
    case "==":
      return "eq";
    case "!==":
    case "!=":
      return "neq";
    default:
      return null;
  }
}

function typeofComparisonPair(
  left: Node,
  right: Node,
): { readonly target: Node; readonly literal: string } | null {
  const l = unwrapExpression(left);
  const r = unwrapExpression(right);
  if (l.type === "UnaryExpression" && l.operator === "typeof") {
    const literal = staticString(r);
    return literal === null ? null : { target: l.argument, literal };
  }
  if (r.type === "UnaryExpression" && r.operator === "typeof") {
    const literal = staticString(l);
    return literal === null ? null : { target: r.argument, literal };
  }
  return null;
}

function iteratorPrototypeHelperMethod(
  callee: ESTree.MemberExpression,
  sourceCode: SourceCode,
): string | null {
  const invoke = getPropertyName(callee);
  if (invoke === null || !FUNCTION_INVOKE_METHODS.has(invoke)) return null;
  return resolveIteratorPrototypeHelper(callee.object, sourceCode, new Set());
}

function resolveIteratorPrototypeHelper(
  node: Node,
  sourceCode: SourceCode,
  seen: Set<TsVariable>,
): string | null {
  const expr = unwrapChain(node);
  if (expr.type === "MemberExpression") {
    const method = getPropertyName(expr);
    if (method === null || !ITERATOR_HELPER_METHODS.has(method)) return null;
    return isGlobalIteratorPrototypeRef(expr.object, sourceCode, seen) ? method : null;
  }
  if (expr.type !== "Identifier") return null;
  const variable = findVariable(sourceCode.getScope(expr), expr.name);
  if (variable === null || seen.has(variable)) return null;
  seen.add(variable);
  const init = stableInitializer(variable, expr);
  if (init !== null) return resolveIteratorPrototypeHelper(init, sourceCode, seen);
  const destructured = destructuredSource(variable, expr);
  if (destructured === null || !ITERATOR_HELPER_METHODS.has(destructured.propName)) return null;
  return isGlobalIteratorPrototypeRef(destructured.source, sourceCode, seen) ? destructured.propName : null;
}

function resolveGlobalIteratorStatic(
  node: Node,
  sourceCode: SourceCode,
  seen: Set<TsVariable>,
): GlobalStaticMethod | null {
  const expr = unwrapChain(node);
  if (expr.type === "MemberExpression") {
    const method = getPropertyName(expr);
    if ((method === "from" || method === "concat") && isGlobalIteratorRef(expr.object, sourceCode, seen)) {
      return method;
    }
    return null;
  }
  if (expr.type !== "Identifier") return null;
  const variable = findVariable(sourceCode.getScope(expr), expr.name);
  if (variable === null || seen.has(variable)) return null;
  seen.add(variable);
  const init = stableInitializer(variable, expr);
  if (init !== null) return resolveGlobalIteratorStatic(init, sourceCode, seen);
  const destructured = destructuredSource(variable, expr);
  if (destructured === null || (destructured.propName !== "from" && destructured.propName !== "concat")) {
    return null;
  }
  return isGlobalIteratorRef(destructured.source, sourceCode, seen) ? destructured.propName : null;
}

function isGlobalIteratorPrototypeRef(
  node: Node,
  sourceCode: SourceCode,
  seen: Set<TsVariable>,
): boolean {
  const expr = unwrapChain(node);
  if (expr.type === "MemberExpression") {
    return getPropertyName(expr) === "prototype" && isGlobalIteratorRef(expr.object, sourceCode, seen);
  }
  if (expr.type !== "Identifier") return false;
  const variable = findVariable(sourceCode.getScope(expr), expr.name);
  if (variable === null || seen.has(variable)) return false;
  seen.add(variable);
  const init = stableInitializer(variable, expr);
  if (init !== null) return isGlobalIteratorPrototypeRef(init, sourceCode, seen);
  const destructured = destructuredSource(variable, expr);
  return (
    destructured !== null &&
    destructured.propName === "prototype" &&
    isGlobalIteratorRef(destructured.source, sourceCode, seen)
  );
}

function isGlobalIteratorRef(
  node: Node,
  sourceCode: SourceCode,
  seen: Set<TsVariable>,
): boolean {
  const expr = unwrapChain(node);
  if (expr.type === "Identifier") {
    if (expr.name === "Iterator" && isUnshadowedValueGlobal(sourceCode, expr)) return true;
    const variable = findVariable(sourceCode.getScope(expr), expr.name);
    if (variable === null || seen.has(variable)) return false;
    seen.add(variable);
    const init = stableInitializer(variable, expr);
    if (init !== null) return isGlobalIteratorRef(init, sourceCode, seen);
    const destructured = destructuredSource(variable, expr);
    return (
      destructured !== null &&
      destructured.propName === "Iterator" &&
      isGlobalThisRef(destructured.source, sourceCode)
    );
  }
  if (expr.type === "MemberExpression") {
    return getPropertyName(expr) === "Iterator" && isGlobalThisRef(expr.object, sourceCode);
  }
  return false;
}

function isGlobalThisRef(node: Node, sourceCode: SourceCode): boolean {
  const expr = unwrapChain(node);
  if (expr.type === "Identifier") {
    return GLOBAL_THIS_NAMES.has(expr.name) && isUnshadowedValueGlobal(sourceCode, expr);
  }
  if (expr.type === "MemberExpression") {
    const prop = getPropertyName(expr);
    return prop !== null && GLOBAL_THIS_NAMES.has(prop) && isGlobalThisRef(expr.object, sourceCode);
  }
  return false;
}

function destructuredSource(variable: TsVariable, useNode: Node): DestructuredSource | null {
  const valueDefs = variable.defs.filter(isValueDefinition);
  if (valueDefs.length !== 1) return null;
  const [def] = valueDefs;
  if (def?.type !== "Variable") return null;
  const declarator = def.node as ESTree.VariableDeclarator;
  if (
    declarator.init === null ||
    declarator.range[1] >= useNode.range[0] ||
    variable.references.some((ref) => ref.isWrite() && ref.init !== true)
  ) {
    return null;
  }
  const prop = findDestructuredProperty(declarator.id, variable.name);
  return prop === null ? null : { source: declarator.init, propName: prop };
}

function findDestructuredProperty(pattern: Node, targetName: string): string | null {
  if (pattern.type !== "ObjectPattern") return null;
  for (const prop of pattern.properties) {
    if (prop.type !== "Property") continue;
    const key = getPropertyName(prop);
    if (key === null) continue;
    const binding = prop.value.type === "AssignmentPattern" ? prop.value.left : prop.value;
    if (binding.type === "Identifier" && binding.name === targetName) return key;
  }
  return null;
}

function isUnreportedIteratorProducer(
  node: Node,
  sourceCode: SourceCode,
  seen: Set<TsVariable>,
): boolean {
  const expr = unwrapChain(node);
  if (expr.type === "CallExpression") {
    return isDirectIteratorProducerCall(expr, sourceCode);
  }
  if (expr.type === "Identifier") {
    const variable = findVariable(sourceCode.getScope(expr), expr.name);
    if (variable === null || seen.has(variable)) return false;
    const init = stableInitializer(variable, expr);
    if (init === null) return false;
    seen.add(variable);
    return isUnreportedIteratorProducer(init, sourceCode, seen);
  }
  if (expr.type === "ConditionalExpression") {
    return (
      isUnreportedIteratorProducer(expr.consequent, sourceCode, new Set(seen)) ||
      isUnreportedIteratorProducer(expr.alternate, sourceCode, new Set(seen))
    );
  }
  if (expr.type === "LogicalExpression") {
    if (expr.operator === "&&") {
      return isUnreportedIteratorProducer(expr.right, sourceCode, seen);
    }
    return (
      isUnreportedIteratorProducer(expr.left, sourceCode, new Set(seen)) ||
      isUnreportedIteratorProducer(expr.right, sourceCode, new Set(seen))
    );
  }
  return false;
}

function isDirectIteratorProducerCall(call: ESTree.CallExpression, sourceCode: SourceCode): boolean {
  const callee = unwrapChain(call.callee);
  if (callee.type === "Identifier") {
    return isLocalGeneratorCall(callee, sourceCode);
  }
  if (callee.type !== "MemberExpression") return false;
  if (callee.computed && isSymbolProducerCall(callee.property, call.arguments, sourceCode)) {
    return true;
  }
  const method = getPropertyName(callee);
  if (method === null) return false;
  if (
    ((method === "call" || method === "apply") && isBuiltinPrototypeProducer(callee.object, sourceCode)) ||
    isLocalSyncGeneratorMethod(callee.object, method, sourceCode, new Set())
  ) {
    return true;
  }
  if (ZERO_ARG_PRODUCER_METHODS.has(method)) {
    if (call.arguments.length !== 0) return false;
    const receiver = unwrapChain(callee.object);
    if (
      receiver.type === "Identifier" &&
      NON_ITERATOR_STATIC_RECEIVERS.has(receiver.name) &&
      isUnshadowedValueGlobal(sourceCode, receiver)
    ) {
      return false;
    }
    return !isCustomLocalProducer(callee.object, method, sourceCode, new Set());
  }
  if (method === "matchAll") {
    const [arg] = call.arguments;
    if (call.arguments.length !== 1 || arg === undefined || arg.type === "SpreadElement") {
      return false;
    }
    return !isCustomLocalProducer(callee.object, method, sourceCode, new Set());
  }
  return false;
}

function isSymbolProducerCall(
  property: Node,
  args: readonly Node[],
  sourceCode: SourceCode,
): boolean {
  if (args.length === 0 && isSymbolMember(property, "iterator", sourceCode)) return true;
  const [arg] = args;
  return (
    args.length === 1 &&
    arg !== undefined &&
    arg.type !== "SpreadElement" &&
    isSymbolMember(property, "matchAll", sourceCode)
  );
}

function isSymbolMember(node: Node, member: string, sourceCode: SourceCode): boolean {
  const expr = unwrapChain(node);
  if (expr.type !== "MemberExpression" || getPropertyName(expr) !== member) return false;
  const obj = unwrapChain(expr.object);
  return obj.type === "Identifier" && obj.name === "Symbol" && isUnshadowedValueGlobal(sourceCode, obj);
}

function isBuiltinPrototypeProducer(node: Node, sourceCode: SourceCode): boolean {
  const expr = unwrapChain(node);
  if (expr.type !== "MemberExpression") return false;
  const producer = getPropertyName(expr);
  if (producer === null) return false;
  const proto = unwrapChain(expr.object);
  if (proto.type !== "MemberExpression" || getPropertyName(proto) !== "prototype") return false;
  const ctor = unwrapChain(proto.object);
  if (ctor.type !== "Identifier" || !isUnshadowedValueGlobal(sourceCode, ctor)) return false;
  if (producer === "matchAll") return ctor.name === "String";
  return ZERO_ARG_PRODUCER_METHODS.has(producer) && BUILTIN_ITERABLE_CTORS.has(ctor.name);
}

function isLocalGeneratorCall(callee: Identifier, sourceCode: SourceCode): boolean {
  const variable = findVariable(sourceCode.getScope(callee), callee.name);
  if (variable === null) return false;
  const valueDefs = variable.defs.filter(isValueDefinition);
  if (valueDefs.length !== 1) return false;
  const [def] = valueDefs;
  if (def?.type === "FunctionName") return isSyncGeneratorFunction(def.node);
  const init = stableInitializer(variable, callee);
  return init !== null && isSyncGeneratorFunction(init);
}

function isLocalSyncGeneratorMethod(
  receiver: Node,
  method: string,
  sourceCode: SourceCode,
  seen: Set<TsVariable>,
): boolean {
  const expr = unwrapChain(receiver);
  if (expr.type === "ObjectExpression") return objectMethodKind(expr, method) === "generator";
  if (expr.type === "ThisExpression") return thisMethodKind(expr, method, sourceCode) === "generator";
  if (expr.type === "NewExpression") {
    const cls = resolveLocalClass(expr.callee, sourceCode);
    return cls !== null && classMethodKind(cls, method, false, sourceCode, new Set()) === "generator";
  }
  if (expr.type === "Identifier") {
    const cls = resolveLocalClass(expr, sourceCode);
    if (cls !== null) return classMethodKind(cls, method, true, sourceCode, new Set()) === "generator";
    const variable = findVariable(sourceCode.getScope(expr), expr.name);
    if (variable === null || seen.has(variable)) return false;
    const init = stableInitializer(variable, expr);
    if (init === null) return false;
    seen.add(variable);
    return isLocalSyncGeneratorMethod(init, method, sourceCode, seen);
  }
  return false;
}

function isCustomLocalProducer(
  receiver: Node,
  method: string,
  sourceCode: SourceCode,
  seen: Set<TsVariable>,
): boolean {
  if (hasNonIteratorTypeAssertion(receiver, method, sourceCode)) return true;
  const expr = unwrapChain(receiver);
  if (expr.type === "ObjectExpression") return objectMethodKind(expr, method) === "non-generator";
  if (expr.type === "ThisExpression") return thisMethodKind(expr, method, sourceCode) === "non-generator";
  if (expr.type === "NewExpression") {
    const cls = resolveLocalClass(expr.callee, sourceCode);
    return cls !== null && classMethodKind(cls, method, false, sourceCode, new Set()) === "non-generator";
  }
  if (expr.type === "MemberExpression" && unwrapChain(expr.object).type === "ThisExpression") {
    return thisPropertyIsCustomProducer(expr, method, sourceCode, seen);
  }
  if (expr.type === "CallExpression") {
    return factoryCallReturnsCustomProducer(expr, method, sourceCode, seen);
  }
  if (expr.type === "Identifier") {
    return identifierIsCustomProducer(expr, method, sourceCode, seen);
  }
  return false;
}

function hasNonIteratorTypeAssertion(node: Node, method: string, sourceCode: SourceCode): boolean {
  let current = node;
  while (
    current.type === "TSAsExpression" ||
    current.type === "TSSatisfiesExpression" ||
    current.type === "TSTypeAssertion"
  ) {
    if (typeNodeDefinesNonIteratorMethod(current.typeAnnotation, method, sourceCode, new Set())) return true;
    current = current.expression;
  }
  return false;
}

function identifierIsCustomProducer(
  expr: Identifier,
  method: string,
  sourceCode: SourceCode,
  seen: Set<TsVariable>,
): boolean {
  const cls = resolveLocalClass(expr, sourceCode);
  if (cls !== null) return classMethodKind(cls, method, true, sourceCode, new Set()) === "non-generator";
  const variable = findVariable(sourceCode.getScope(expr), expr.name);
  if (variable === null || seen.has(variable)) return false;
  if (variableTypeDefinesNonIteratorMethod(variable, method, sourceCode)) return true;
  const init = stableInitializer(variable, expr);
  if (init === null) return false;
  seen.add(variable);
  return isCustomLocalProducer(init, method, sourceCode, seen);
}

function thisPropertyIsCustomProducer(
  member: ESTree.MemberExpression,
  method: string,
  sourceCode: SourceCode,
  seen: Set<TsVariable>,
): boolean {
  const propName = getPropertyName(member);
  if (propName === null) return false;
  const owner = enclosingThisOwner(unwrapChain(member.object) as ESTree.ThisExpression);
  if (owner?.kind !== "class") return false;
  const propDef = findClassPropertyDefinition(owner.cls, propName, owner.isStatic, sourceCode, new Set());
  if (propDef === null) return false;
  const typeAnnotation = (propDef as { readonly typeAnnotation?: { readonly typeAnnotation: Node } | null }).typeAnnotation;
  if (typeAnnotation != null && typeNodeDefinesNonIteratorMethod(typeAnnotation.typeAnnotation, method, sourceCode, new Set())) {
    return true;
  }
  return propDef.value !== null && isCustomLocalProducer(propDef.value, method, sourceCode, seen);
}

function findClassPropertyDefinition(
  cls: LocalClass,
  propName: string,
  isStatic: boolean,
  sourceCode: SourceCode,
  seen: Set<LocalClass>,
): ESTree.PropertyDefinition | null {
  if (seen.has(cls)) return null;
  seen.add(cls);
  for (const member of cls.body.body) {
    if (member.type === "PropertyDefinition" && member.static === isStatic && getPropertyName(member) === propName) {
      return member;
    }
  }
  if (cls.superClass === null) return null;
  const parentCls = resolveLocalClass(cls.superClass, sourceCode);
  return parentCls === null ? null : findClassPropertyDefinition(parentCls, propName, isStatic, sourceCode, seen);
}

function factoryCallReturnsCustomProducer(
  call: ESTree.CallExpression,
  method: string,
  sourceCode: SourceCode,
  seen: Set<TsVariable>,
): boolean {
  const callee = unwrapChain(call.callee);
  if (callee.type !== "Identifier") return false;
  const fn = resolveLocalFunction(callee, sourceCode);
  if (fn === null || fn.async || fn.generator) return false;
  const returns = returnedExpressions(fn);
  return returns.length > 0 && returns.every((ret) => isCustomLocalProducer(ret, method, sourceCode, new Set(seen)));
}

function resolveLocalFunction(
  callee: Identifier,
  sourceCode: SourceCode,
): ESTree.Function | ESTree.ArrowFunctionExpression | null {
  const variable = findVariable(sourceCode.getScope(callee), callee.name);
  if (variable === null) return null;
  const valueDefs = variable.defs.filter(isValueDefinition);
  if (valueDefs.length !== 1) return null;
  const [def] = valueDefs;
  if (def?.type === "FunctionName") return def.node as ESTree.Function;
  const init = stableInitializer(variable, callee);
  if (init === null) return null;
  const unwrapped = unwrapExpression(init);
  return unwrapped.type === "ArrowFunctionExpression" || unwrapped.type === "FunctionExpression"
    ? unwrapped
    : null;
}

function returnedExpressions(fn: ESTree.Function | ESTree.ArrowFunctionExpression): Node[] {
  if (fn.type === "ArrowFunctionExpression" && fn.body.type !== "BlockStatement") {
    return [fn.body];
  }
  if (fn.body === null || fn.body.type !== "BlockStatement") return [];
  const results: Node[] = [];
  for (const stmt of fn.body.body) {
    if (stmt.type === "ReturnStatement" && stmt.argument !== null) {
      results.push(stmt.argument);
    }
  }
  return results;
}

function variableTypeDefinesNonIteratorMethod(
  variable: TsVariable,
  method: string,
  sourceCode: SourceCode,
): boolean {
  const valueDefs = variable.defs.filter(isValueDefinition);
  if (valueDefs.length !== 1) return false;
  const [def] = valueDefs;
  if (def === undefined) return false;
  let idNode: Node | null = null;
  if (def.type === "Parameter") idNode = def.name;
  else if (def.type === "Variable") idNode = (def.node as ESTree.VariableDeclarator).id;
  if (idNode === null) return false;
  const annotation = (idNode as { readonly typeAnnotation?: { readonly typeAnnotation: Node } | null }).typeAnnotation;
  return annotation != null && typeNodeDefinesNonIteratorMethod(annotation.typeAnnotation, method, sourceCode, new Set());
}

function typeNodeDefinesNonIteratorMethod(
  typeNode: Node,
  method: string,
  sourceCode: SourceCode,
  seen: Set<string>,
): boolean {
  if (typeNode.type === "TSTypeLiteral") {
    return typeMembersDefineNonIteratorMethod(typeNode.members, method);
  }
  if (typeNode.type === "TSIntersectionType") {
    return typeNode.types.some((part) => typeNodeDefinesNonIteratorMethod(part, method, sourceCode, seen));
  }
  if (typeNode.type === "TSTypeReference" && typeNode.typeName.type === "Identifier") {
    const typeName = typeNode.typeName.name;
    if (seen.has(typeName)) return false;
    seen.add(typeName);
    return resolveLocalTypeDefinesNonIteratorMethod(typeName, method, sourceCode, seen);
  }
  return false;
}

function resolveLocalTypeDefinesNonIteratorMethod(
  typeName: string,
  method: string,
  sourceCode: SourceCode,
  seen: Set<string>,
): boolean {
  for (const rawStmt of sourceCode.ast.body) {
    const stmt = rawStmt.type === "ExportNamedDeclaration" && rawStmt.declaration !== null ? rawStmt.declaration : rawStmt;
    if (stmt.type === "TSInterfaceDeclaration" && stmt.id.name === typeName) {
      return (
        typeMembersDefineNonIteratorMethod(stmt.body.body, method) ||
        interfaceExtendsDefineNonIteratorMethod(stmt, method, sourceCode, seen)
      );
    }
    if (stmt.type === "TSTypeAliasDeclaration" && stmt.id.name === typeName) {
      return typeNodeDefinesNonIteratorMethod(stmt.typeAnnotation, method, sourceCode, seen);
    }
  }
  return false;
}

function interfaceExtendsDefineNonIteratorMethod(
  stmt: Extract<Node, { type: "TSInterfaceDeclaration" }>,
  method: string,
  sourceCode: SourceCode,
  seen: Set<string>,
): boolean {
  for (const heritage of stmt.extends ?? []) {
    if (heritage.expression.type !== "Identifier") continue;
    const baseName = heritage.expression.name;
    if (seen.has(baseName)) continue;
    seen.add(baseName);
    if (resolveLocalTypeDefinesNonIteratorMethod(baseName, method, sourceCode, seen)) return true;
  }
  return false;
}

function typeMembersDefineNonIteratorMethod(members: readonly Node[], method: string): boolean {
  for (const member of members) {
    if (member.type === "TSMethodSignature" && typeKeyMatches(member.key, member.computed, method)) {
      const ret = (member as { readonly returnType?: { readonly typeAnnotation: Node } | null }).returnType?.typeAnnotation;
      return ret != null && isNonIteratorReturnType(ret);
    }
    if (member.type === "TSPropertySignature" && typeKeyMatches(member.key, member.computed, method)) {
      const propType = (member as { readonly typeAnnotation?: { readonly typeAnnotation: Node } | null }).typeAnnotation?.typeAnnotation;
      if (propType?.type === "TSFunctionType") {
        const ret = (propType as { readonly returnType?: { readonly typeAnnotation: Node } | null }).returnType?.typeAnnotation;
        return ret != null && isNonIteratorReturnType(ret);
      }
    }
  }
  return false;
}

function typeKeyMatches(key: Node, computed: boolean, target: string): boolean {
  if (computed) return staticString(key) === target;
  if (key.type === "Identifier") return key.name === target;
  return key.type === "Literal" && String(key.value) === target;
}

function isNonIteratorReturnType(typeNode: Node): boolean {
  if (typeNode.type === "TSArrayType" || typeNode.type === "TSTupleType") return true;
  if (typeNode.type === "TSParenthesizedType") {
    return isNonIteratorReturnType(typeNode.typeAnnotation);
  }
  if (typeNode.type === "TSUnionType") {
    const nonNullish = typeNode.types.filter(
      (part) => part.type !== "TSUndefinedKeyword" && part.type !== "TSNullKeyword",
    );
    return nonNullish.length > 0 && nonNullish.every(isNonIteratorReturnType);
  }
  if (typeNode.type === "TSTypeOperator" && typeNode.operator === "readonly" && typeNode.typeAnnotation != null) {
    return isNonIteratorReturnType(typeNode.typeAnnotation);
  }
  return (
    typeNode.type === "TSTypeReference" &&
    typeNode.typeName.type === "Identifier" &&
    NON_ITERATOR_RETURN_TYPE_REFS.has(typeNode.typeName.name)
  );
}

function thisMethodKind(
  thisNode: ESTree.ThisExpression,
  name: string,
  sourceCode: SourceCode,
): MethodKind {
  const owner = enclosingThisOwner(thisNode);
  if (owner === null) return "none";
  return owner.kind === "class"
    ? classMethodKind(owner.cls, name, owner.isStatic, sourceCode, new Set())
    : objectMethodKind(owner.obj, name);
}

function enclosingThisOwner(thisNode: ESTree.ThisExpression): ThisOwner | null {
  let current: Node = thisNode;
  for (let parent = parentOf(current); parent !== null; current = parent, parent = parentOf(current)) {
    const resolved = ownerAtParent(parent, current);
    if (resolved !== undefined) return resolved;
  }
  return null;
}

function ownerAtParent(parent: Node, child: Node): ThisOwner | null | undefined {
  switch (parent.type) {
    case "FunctionDeclaration":
      return null;
    case "StaticBlock":
      return classOwnerFromBody(parentOf(parent), true);
    case "MethodDefinition":
    case "PropertyDefinition":
      return classOwnerFromBody(parentOf(parent), parent.static);
    case "Property": {
      if (parent.value !== child) return undefined;
      const obj = parentOf(parent);
      return obj?.type === "ObjectExpression" ? { kind: "object", obj } : undefined;
    }
    case "FunctionExpression":
      return isMemberFunctionOwner(parentOf(parent)) ? undefined : null;
    default:
      return undefined;
  }
}

function classOwnerFromBody(body: Node | null, isStatic: boolean): ThisOwner | null {
  if (body?.type !== "ClassBody") return null;
  const cls = parentOf(body);
  return cls?.type === "ClassDeclaration" || cls?.type === "ClassExpression"
    ? { kind: "class", cls, isStatic }
    : null;
}

function isMemberFunctionOwner(owner: Node | null): boolean {
  return owner?.type === "MethodDefinition" || owner?.type === "Property";
}

function resolveLocalClass(node: Node, sourceCode: SourceCode): LocalClass | null {
  const callee = unwrapExpression(node);
  if (callee.type === "ClassExpression") return callee;
  if (callee.type !== "Identifier") return null;
  const variable = findVariable(sourceCode.getScope(callee), callee.name);
  if (variable === null) return null;
  const valueDefs = variable.defs.filter(isValueDefinition);
  if (valueDefs.length !== 1) return null;
  const [def] = valueDefs;
  if (def?.type === "ClassName") return def.node as LocalClass;
  const init = stableInitializer(variable, callee);
  if (init === null) return null;
  const unwrapped = unwrapExpression(init);
  return unwrapped.type === "ClassExpression" ? unwrapped : null;
}

function objectMethodKind(
  obj: ESTree.ObjectExpression,
  name: string,
): MethodKind {
  for (const prop of obj.properties) {
    if (prop.type !== "Property" || getPropertyName(prop) !== name) continue;
    if (prop.kind === "get") return "non-generator";
    if (prop.kind === "init") return isSyncGeneratorFunction(prop.value) ? "generator" : "non-generator";
  }
  return "none";
}

function classMethodKind(
  cls: LocalClass,
  name: string,
  isStatic: boolean,
  sourceCode: SourceCode,
  seen: Set<LocalClass>,
): MethodKind {
  if (seen.has(cls)) return "none";
  seen.add(cls);
  const own = ownClassMethodKind(cls.body, name, isStatic);
  if (own !== "none") return own;
  if (cls.superClass === null) return "none";
  const parentCls = resolveLocalClass(cls.superClass, sourceCode);
  return parentCls === null ? "none" : classMethodKind(parentCls, name, isStatic, sourceCode, seen);
}

function ownClassMethodKind(
  body: ESTree.ClassBody,
  name: string,
  isStatic: boolean,
): MethodKind {
  for (const member of body.body) {
    const kind = classMemberKind(member, name, isStatic);
    if (kind !== "none") return kind;
  }
  return "none";
}

function classMemberKind(member: Node, name: string, isStatic: boolean): MethodKind {
  if (member.type === "MethodDefinition" && member.static === isStatic && getPropertyName(member) === name) {
    if (member.kind === "get") return "non-generator";
    if (member.kind === "method") return isSyncGeneratorFunction(member.value) ? "generator" : "non-generator";
  }
  if (member.type === "PropertyDefinition" && member.static === isStatic && getPropertyName(member) === name) {
    return member.value !== null && isSyncGeneratorFunction(member.value) ? "generator" : "non-generator";
  }
  return "none";
}

function isValueDefinition(def: TsDefinition): boolean {
  if ((def.type as string) === "Type" || def.isVariableDefinition === false) return false;
  if (def.type === "ImportBinding") {
    const specifier = def.node as { readonly importKind?: string };
    const declaration = def.parent as { readonly importKind?: string } | undefined;
    if (specifier.importKind === "type" || declaration?.importKind === "type") return false;
  }
  return true;
}

function isUnshadowedValueGlobal(sourceCode: SourceCode, identifier: Identifier): boolean {
  if (isUnshadowedGlobal(sourceCode, identifier)) return true;
  const variable = findVariable(sourceCode.getScope(identifier), identifier.name);
  if (variable === null) return true;
  return !variable.defs.some(isValueDefinition);
}

function stableInitializer(variable: TsVariable, useNode: Node): ESTree.Expression | null {
  const valueDefs = variable.defs.filter(isValueDefinition);
  if (valueDefs.length !== 1) return null;
  const [def] = valueDefs;
  if (def?.type !== "Variable") return null;
  const declarator = def.node as ESTree.VariableDeclarator;
  if (
    declarator.id.type !== "Identifier" ||
    declarator.init === null ||
    declarator.range[1] >= useNode.range[0] ||
    variable.references.some((ref) => ref.isWrite() && ref.init !== true)
  ) {
    return null;
  }
  return declarator.init;
}

function isSyncGeneratorFunction(node: Node): boolean {
  const expr = unwrapExpression(node);
  return (
    (expr.type === "FunctionDeclaration" || expr.type === "FunctionExpression") &&
    expr.generator &&
    !expr.async
  );
}

function helperMessageId(method: string): HelperMessageId {
  if (method === "toArray") return "toArray";
  if (method === "flatMap") return "flatMap";
  if (SHORT_CIRCUIT_HELPER_METHODS.has(method)) return "shortCircuit";
  return "transform";
}
