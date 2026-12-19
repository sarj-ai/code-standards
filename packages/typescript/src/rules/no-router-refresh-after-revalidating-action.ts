/**
 * @fileoverview no-router-refresh-after-revalidating-action — a Server Action that revalidates already returns the
 * re-rendered route, so a following `router.refresh()` requests and renders it a second time.
 */

import { defineRule, type ESTree, type Identifier, type Node, type SourceCode } from "../types.js";
import { forEachOwnAstChild, parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { importSpecifierName } from "../utils/import-specifier-name.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { stableConstInitializer } from "../utils/stable-value-binding.js";
import { getPropertyName } from "../utils/static-string.js";
import { hasDirective, importBinding } from "./_import-binding.js";
import { relativeModulePath } from "./_relative-module.js";
import { fileFingerprint, parseModuleSource, readSmallRegularFile } from "./_shadcn-project.js";

const NAME = "no-router-refresh-after-revalidating-action";
const REVALIDATORS: ReadonlySet<string> = new Set(["revalidatePath", "revalidateTag", "updateTag"]);

type FunctionNode = ESTree.Function | ESTree.ArrowFunctionExpression;

interface ActionModule {
  /** Local names bound to `next/cache` value imports, mapped to their imported names. */
  readonly cacheFunctions: Map<string, string>;
  /** Top-level function declarations and `const` function initializers by local name. */
  readonly functions: Map<string, FunctionNode>;
  /** Exported name to local name. */
  readonly exported: Map<string, string>;
}

/** Per action module: the exported names whose every normal return follows an immediate revalidation. */
const actionModules = new Map<string, { readonly fingerprint: string; readonly revalidating: ReadonlySet<string> }>();

export default defineRule({
  meta: {
    type: "suggestion",
    docs: { description: "Do not call router.refresh() after awaiting a Server Action that always revalidates.", url: docsUrl(NAME) },
    schema: [],
    messages: {
      noRouterRefreshAfterRevalidatingAction:
        "The awaited Server Action always revalidates, so its response already re-renders this route; remove router.refresh().",
    },
  },
  createOnce(context) {
    let sourceCode: SourceCode;
    return {
      before() {
        sourceCode = context.sourceCode;
        const file = { filename: context.filename, cwd: context.cwd };
        const text = sourceCode.text;
        return text.includes("refresh") && text.includes("next/navigation") && !(isTestFile(file) || isGeneratedFile(file, text));
      },
      CallExpression(node) {
        const action = refreshedAction(node);
        if (action === null || !isRouter(sourceCode, action.receiver)) return;
        const binding = importBinding(sourceCode, action.callee);
        if (binding === null || binding.imported === "default" || binding.imported === "*") return;
        const path = relativeModulePath(context.filename, binding.source);
        if (path !== null && revalidatingActions(path).has(binding.imported)) {
          context.report({ node, messageId: "noRouterRefreshAfterRevalidatingAction" });
        }
      },
    };
  },
});

/** The receiver of a `receiver.refresh()` statement and the identifier of the action awaited just before it. */
function refreshedAction(node: ESTree.CallExpression): { readonly receiver: Identifier; readonly callee: Identifier } | null {
  const callee = unwrapExpression(node.callee);
  if (node.arguments.length > 0 || callee.type !== "MemberExpression" || getPropertyName(callee) !== "refresh") return null;
  const receiver = unwrapExpression(callee.object);
  const statement = parentOf(node);
  const block = statement === null ? null : parentOf(statement);
  if (receiver.type !== "Identifier" || statement?.type !== "ExpressionStatement" || block?.type !== "BlockStatement") return null;
  const action = precedingAction(block.body, block.body.indexOf(statement));
  return action?.type === "Identifier" ? { receiver, callee: action } : null;
}

/** The awaited action whose completion is the last await before `index` in `statements`. */
function precedingAction(statements: readonly Node[], index: number): Node | null {
  for (let position = index - 1; position >= 0; position--) {
    const statement = statements[position];
    if (statement === undefined || !contains(statement, isAwait)) continue;
    return statement.type === "TryStatement" ? actionCompletingTry(statement) : awaitedCallee(statement);
  }
  return null;
}

function contains(node: Node, matches: (node: Node) => boolean): boolean {
  if (matches(node)) return true;
  if (node.type === "ArrowFunctionExpression" || node.type === "FunctionExpression" || node.type === "FunctionDeclaration") return false;
  return forEachOwnAstChild(node, (child) => contains(child, matches));
}

function isAwait(node: Node): boolean {
  return node.type === "AwaitExpression" || (node.type === "ForOfStatement" && node.await);
}

/** An action awaited at the end of a `try` block whose `catch` always leaves, so code after the `try` ran after it. */
function actionCompletingTry(statement: ESTree.TryStatement): Node | null {
  const handlerBody = statement.handler?.body.body ?? [];
  const last = handlerBody.at(-1);
  if (statement.finalizer !== null || (last?.type !== "ReturnStatement" && last?.type !== "ThrowStatement") ||
    handlerBody.some((handled) => contains(handled, isAwait))) return null;
  return precedingAction(statement.block.body, statement.block.body.length);
}

/** The callee of `await action(...)` used as a statement, a `const` initializer or an assignment's value. */
function awaitedCallee(statement: Node): Node | null {
  let expression: Node | null | undefined = null;
  if (statement.type === "ExpressionStatement") {
    expression = unwrapExpression(statement.expression);
    if (expression.type === "AssignmentExpression") expression = expression.right;
  } else if (statement.type === "VariableDeclaration") {
    // Earlier declarators finish first, so only the last one can await the action that the refresh follows.
    expression = statement.declarations.at(-1)?.init;
  }
  const awaited = expression === null || expression === undefined ? null : unwrapExpression(expression);
  if (awaited?.type !== "AwaitExpression") return null;
  const call = unwrapExpression(awaited.argument);
  return call.type === "CallExpression" && !call.optional ? unwrapExpression(call.callee) : null;
}

function isRouter(sourceCode: SourceCode, receiver: Identifier): boolean {
  const initializer = stableConstInitializer(sourceCode, receiver);
  if (initializer === null) return false;
  const value = unwrapExpression(initializer.value);
  if (value.type !== "CallExpression" || value.arguments.length > 0) return false;
  const binding = importBinding(sourceCode, value.callee);
  return binding?.source === "next/navigation" && binding.imported === "useRouter";
}

function revalidatingActions(path: string): ReadonlySet<string> {
  const fingerprint = fileFingerprint(path);
  const cached = actionModules.get(path);
  if (cached?.fingerprint === fingerprint) return cached.revalidating;
  const revalidating = new Set<string>();
  const module = readActionModule(path);
  for (const [name, local] of module?.exported ?? []) {
    const action = module?.functions.get(local);
    if (module !== null && action !== undefined && alwaysRevalidates(action, module.cacheFunctions)) revalidating.add(name);
  }
  actionModules.set(path, { fingerprint, revalidating });
  return revalidating;
}

function readActionModule(path: string): ActionModule | null {
  const source = readSmallRegularFile(path);
  if (source === null || !source.includes("use server") || !(source.includes("revalidate") || source.includes("updateTag"))) return null;
  const program = parseModuleSource({ path, source });
  if (program === null || !hasDirective(program, "use server")) return null;
  const module: ActionModule = { cacheFunctions: new Map(), functions: new Map(), exported: new Map() };
  for (const statement of program.body) {
    if (statement.type === "ImportDeclaration") readCacheImport(module, statement);
    else if (statement.type === "ExportNamedDeclaration") readExport(module, statement);
    else readDeclaration(module, statement, false);
  }
  return module.cacheFunctions.size === 0 ? null : module;
}

function readCacheImport(module: ActionModule, statement: ESTree.ImportDeclaration): void {
  if (statement.source.value !== "next/cache" || statement.importKind === "type") return;
  for (const specifier of statement.specifiers) {
    if (specifier.type === "ImportSpecifier" && specifier.importKind !== "type") module.cacheFunctions.set(specifier.local.name, importSpecifierName(specifier));
  }
}

function readExport(module: ActionModule, statement: ESTree.ExportNamedDeclaration): void {
  if (statement.declaration !== null) readDeclaration(module, statement.declaration, true);
  if (statement.source !== null || statement.exportKind === "type") return;
  for (const specifier of statement.specifiers) {
    if (specifier.exportKind !== "type" && specifier.exported.type === "Identifier" && specifier.local.type === "Identifier")
      module.exported.set(specifier.exported.name, specifier.local.name);
  }
}

function readDeclaration(module: ActionModule, declaration: Node, exported: boolean): void {
  if (declaration.type === "FunctionDeclaration" && declaration.id !== null) {
    module.functions.set(declaration.id.name, declaration);
    if (exported) module.exported.set(declaration.id.name, declaration.id.name);
    return;
  }
  if (declaration.type !== "VariableDeclaration" || declaration.kind !== "const") return;
  for (const { id, init } of declaration.declarations) {
    const value = init === null ? null : unwrapExpression(init);
    if (id.type !== "Identifier" || (value?.type !== "ArrowFunctionExpression" && value?.type !== "FunctionExpression")) continue;
    module.functions.set(id.name, value);
    if (exported) module.exported.set(id.name, id.name);
  }
}

/** Whether a top-level `next/cache` revalidation precedes every return of the action's body, including its end. */
function alwaysRevalidates(action: FunctionNode, cacheFunctions: ReadonlyMap<string, string>): boolean {
  if (!action.async || action.generator || action.body?.type !== "BlockStatement") return false;
  const shadowed = declaredNames(action);
  for (const statement of action.body.body) {
    if (isRevalidation(statement, cacheFunctions, shadowed)) return true;
    if (contains(statement, (node) => node.type === "ReturnStatement")) return false;
  }
  return false;
}

/** Every identifier in the action's parameters or its own declarations, which may shadow a module import. */
function declaredNames(action: FunctionNode): ReadonlySet<string> {
  const names = new Set<string>();
  const collect = (pattern: Node) => contains(pattern, (node) => {
    if (node.type === "Identifier") names.add(node.name);
    return false;
  });
  for (const parameter of action.params) collect(parameter);
  if (action.body !== null) {
    contains(action.body, (node) => {
      if (node.type === "VariableDeclarator") collect(node.id);
      else if ((node.type === "FunctionDeclaration" || node.type === "ClassDeclaration") && node.id !== null) names.add(node.id.name);
      else if (node.type === "CatchClause" && node.param !== null) collect(node.param);
      return false;
    });
  }
  return names;
}

function isRevalidation(statement: Node, cacheFunctions: ReadonlyMap<string, string>, shadowed: ReadonlySet<string>): boolean {
  if (statement.type !== "ExpressionStatement") return false;
  const call = unwrapExpression(statement.expression);
  if (call.type !== "CallExpression" || call.optional || call.callee.type !== "Identifier" || shadowed.has(call.callee.name)) return false;
  const imported = cacheFunctions.get(call.callee.name);
  if (imported === undefined || !REVALIDATORS.has(imported) || call.arguments.some((argument) => argument.type === "SpreadElement")) return false;
  // A second `revalidateTag` argument is a stale-while-revalidate profile, which leaves the action response unrendered.
  return imported !== "revalidateTag" || call.arguments.length === 1;
}
