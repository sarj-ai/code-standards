/**
 * @fileoverview no-rsc-sequential-data-waterfalls — run independent awaited reads concurrently in Server Components and route loaders.
 */

import { defineRule, type ESTree, type Node } from "../types.js";
import { forEachOwnAstChild, parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isScriptFile, isTestFile, scopedFilename } from "../utils/paths.js";

const NAME = "no-rsc-sequential-data-waterfalls";
const ROUTE_ENTRY_RE = /(?:^|\/)app\/(?:.*\/)?(?:page|layout|template|default)\.[cm]?[jt]sx?$/u;
const ROUTE_HANDLER_RE = /(?:^|\/)app\/(?:.*\/)?route\.[cm]?[jt]sx?$/u;
const READ_ROUTE_HANDLERS: ReadonlySet<string> = new Set(["GET", "HEAD"]);
const INSTANT_PROMISE_PROPS: ReadonlySet<string> = new Set(["params", "searchParams"]);
const INSTANT_REQUEST_READS: ReadonlySet<string> = new Set(["cookies", "draftMode", "headers"]);
const JSX_FILE_RE = /\.[jt]sx$/u;
const SIDE_EFFECT_PREFIX_RE =
  /^(?:set|save|create|insert|update|upsert|delete|remove|destroy|write|put|post|patch|send|emit|publish|dispatch|notify|log|audit|track|redirect|notFound|revalidate|invalidate|assert|require|verify|authorize|authenticate|ensure|guard|check|connect|close|flush|commit|rollback|lock|unlock|acquire|release|start|stop|init|setup|migrate|seed|clear|reset|purge|revoke|sign|logout|login|register|mutate|execute|run)(?:[A-Z0-9_]|$)/u;

type AsyncFunction = ESTree.Function | ESTree.ArrowFunctionExpression;

interface FileScope {
  readonly isRouteEntry: boolean;
  readonly isRouteHandler: boolean;
  readonly isJsxFile: boolean;
}

interface AwaitedBinding {
  readonly statement: ESTree.VariableDeclaration;
  readonly awaitExpression: ESTree.AwaitExpression;
  readonly bindings: ReadonlySet<string>;
}

function hasClientOrServerDirective(program: ESTree.Program): boolean {
  for (const statement of program.body) {
    if (statement.type !== "ExpressionStatement" || statement.directive == null) return false;
    if (statement.directive === "use client" || statement.directive === "use server") return true;
  }
  return false;
}

function isEligibleAsyncFunction(fn: AsyncFunction, scope: FileScope): boolean {
  if (!fn.async || fn.body?.type !== "BlockStatement") return false;
  if (scope.isRouteEntry || isLoaderFunction(fn) || (scope.isRouteHandler && isReadRouteHandler(fn))) return true;
  return scope.isJsxFile && containsJsx(fn.body);
}

function isReadRouteHandler(fn: AsyncFunction): boolean {
  if (fn.type === "FunctionDeclaration" && fn.id !== null) {
    return READ_ROUTE_HANDLERS.has(fn.id.name);
  }
  const parent = parentOf(fn);
  if (parent?.type === "VariableDeclarator" && parent.init === fn && parent.id.type === "Identifier") {
    return READ_ROUTE_HANDLERS.has(parent.id.name);
  }
  return false;
}

function isLoaderFunction(fn: AsyncFunction): boolean {
  const parent = parentOf(fn);
  if (parent?.type === "Property" && !parent.computed && parent.value === fn) {
    return parent.key.type === "Identifier" && parent.key.name === "loader";
  }
  if (fn.type === "FunctionDeclaration" && fn.id?.name === "loader") return true;
  if (parent?.type === "VariableDeclarator" && parent.init === fn && parent.id.type === "Identifier") {
    return parent.id.name === "loader";
  }
  return false;
}

function containsJsx(node: Node): boolean {
  if (node.type === "JSXElement" || node.type === "JSXFragment") return true;
  if (node.type === "ArrowFunctionExpression" || node.type === "FunctionDeclaration" || node.type === "FunctionExpression") {
    return false;
  }
  return forEachOwnAstChild(node, containsJsx, (key) => key !== "tokens" && key !== "comments");
}

function inspectBlockStatements(
  statements: readonly ESTree.Statement[],
  report: (node: ESTree.AwaitExpression) => void,
): void {
  let activeBindings: Set<string> | null = null;
  let reportedRun = false;

  for (const statement of statements) {
    const current = extractAwaitedBinding(statement);
    if (current === null) {
      if (activeBindings !== null && absorbPureSyncConst(statement, activeBindings)) {
        continue;
      }
      activeBindings = null;
      reportedRun = false;
      inspectNestedBlocks(statement, report);
      continue;
    }
    const { argument } = current.awaitExpression;
    const isDependent = activeBindings !== null && expressionReferencesAny(argument, activeBindings);
    if (!isDependent && isInstantRequestRead(argument)) continue;
    if (activeBindings === null || isDependent) {
      activeBindings = new Set(current.bindings);
      reportedRun = false;
      continue;
    }
    if (!reportedRun) {
      report(current.awaitExpression);
      reportedRun = true;
    }
    for (const name of current.bindings) activeBindings.add(name);
  }
}

/** Next.js already holds these values, so running them beside another read saves no time. */
function isInstantRequestRead(argument: Node): boolean {
  const node = unwrapExpression(argument);
  if (node.type === "Identifier") return INSTANT_PROMISE_PROPS.has(node.name);
  if (node.type === "MemberExpression") {
    return !node.computed && node.property.type === "Identifier" && INSTANT_PROMISE_PROPS.has(node.property.name);
  }
  return node.type === "CallExpression" && node.callee.type === "Identifier" && INSTANT_REQUEST_READS.has(node.callee.name);
}

function absorbPureSyncConst(statement: ESTree.Statement, activeBindings: Set<string>): boolean {
  if (statement.type !== "VariableDeclaration" || statement.kind !== "const") return false;
  const derivedBindings: string[] = [];
  for (const declarator of statement.declarations) {
    if (declarator.init === null || !isPureSyncExpression(declarator.init)) return false;
    if (expressionReferencesAny(declarator.init, activeBindings)) {
      const names = new Set<string>();
      collectPatternBindings(declarator.id, names);
      for (const name of names) derivedBindings.push(name);
    }
  }
  for (const name of derivedBindings) activeBindings.add(name);
  return true;
}

function isPureSyncExpression(node: Node): boolean {
  const expr = unwrapExpression(node);
  switch (expr.type) {
    case "Literal":
    case "Identifier":
    case "ThisExpression":
      return true;
    case "TemplateLiteral":
      return expr.expressions.every((child) => isPureSyncExpression(child));
    case "UnaryExpression":
      return expr.operator !== "delete" && isPureSyncExpression(expr.argument);
    case "BinaryExpression":
    case "LogicalExpression":
      return isPureSyncExpression(expr.left) && isPureSyncExpression(expr.right);
    case "ConditionalExpression":
      return (
        isPureSyncExpression(expr.test) &&
        isPureSyncExpression(expr.consequent) &&
        isPureSyncExpression(expr.alternate)
      );
    case "ChainExpression":
      return isPureSyncExpression(expr.expression);
    case "MemberExpression":
      return isPureSyncExpression(expr.object) && (!expr.computed || isPureSyncExpression(expr.property));
    case "ArrayExpression":
      return expr.elements.every((el) => el === null || isPureSyncExpression(el));
    case "SpreadElement":
      return isPureSyncExpression(expr.argument);
    case "ObjectExpression":
      return expr.properties.every((prop) => {
        if (prop.type === "SpreadElement") return isPureSyncExpression(prop.argument);
        return (!prop.computed || isPureSyncExpression(prop.key)) && isPureSyncExpression(prop.value);
      });
    default:
      return false;
  }
}


function inspectNestedBlocks(
  statement: ESTree.Statement,
  report: (node: ESTree.AwaitExpression) => void,
): void {
  if (statement.type === "BlockStatement") {
    inspectBlockStatements(statement.body, report);
    return;
  }
  if (statement.type === "TryStatement") {
    inspectBlockStatements(statement.block.body, report);
    if (statement.handler !== null) inspectBlockStatements(statement.handler.body.body, report);
    if (statement.finalizer !== null) inspectBlockStatements(statement.finalizer.body, report);
    return;
  }
  if (statement.type === "IfStatement") {
    inspectNestedBlocks(statement.consequent, report);
    if (statement.alternate !== null) inspectNestedBlocks(statement.alternate, report);
  }
}

function extractAwaitedBinding(statement: ESTree.Statement): AwaitedBinding | null {
  if (statement.type !== "VariableDeclaration" || statement.declarations.length !== 1) return null;
  const declarator = statement.declarations[0];
  if (declarator === undefined || declarator.init === null) return null;
  const init = unwrapExpression(declarator.init);
  if (init.type !== "AwaitExpression" || isLikelySideEffect(init.argument)) return null;
  const bindings = new Set<string>();
  collectPatternBindings(declarator.id, bindings);
  if (bindings.size === 0) return null;
  return { statement, awaitExpression: init, bindings };
}

function isLikelySideEffect(argument: Node): boolean {
  const name = calleeActionName(argument);
  return name !== null && SIDE_EFFECT_PREFIX_RE.test(name);
}

function calleeActionName(expression: Node): string | null {
  const node = unwrapExpression(expression);
  if (node.type !== "CallExpression") return null;
  const callee = unwrapExpression(node.callee);
  if (callee.type === "Identifier") return callee.name;
  if (callee.type === "MemberExpression" && !callee.computed && callee.property.type === "Identifier") {
    return callee.property.name;
  }
  return null;
}

function collectPatternBindings(pattern: Node, out: Set<string>): void {
  switch (pattern.type) {
    case "Identifier": {
      out.add(pattern.name);
      return;
    }
    case "AssignmentPattern": {
      collectPatternBindings(pattern.left, out);
      return;
    }
    case "RestElement": {
      collectPatternBindings(pattern.argument, out);
      return;
    }
    case "ArrayPattern": {
      for (const element of pattern.elements) {
        if (element !== null) collectPatternBindings(element, out);
      }
      return;
    }
    case "ObjectPattern": {
      for (const property of pattern.properties) {
        if (property.type === "RestElement") collectPatternBindings(property.argument, out);
        else collectPatternBindings(property.value, out);
      }
      return;
    }
    default:
      return;
  }
}

function expressionReferencesAny(node: Node, names: ReadonlySet<string>): boolean {
  if (node.type.startsWith("TS")) return false;
  if (node.type === "Identifier") {
    const parent = parentOf(node);
    if (
      (parent?.type === "MemberExpression" && !parent.computed && parent.property === node) ||
      (parent?.type === "Property" && !parent.computed && parent.key === node)
    ) {
      return false;
    }
    return names.has(node.name);
  }
  return forEachOwnAstChild(node, (child) => expressionReferencesAny(child, names), (key) => key !== "tokens" && key !== "comments");
}

export default defineRule({
  meta: {
    type: "suggestion",
    docs: {
      description: "Run independent awaited reads concurrently with Promise.all in Server Components and route loaders.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      sequentialWaterfall:
        "This awaited read does not depend on the preceding await. Combine independent reads with `await Promise.all([...])` to eliminate sequential waterfalls.",
    },
  },
  createOnce(context) {
    let fileScope: FileScope = { isRouteEntry: false, isRouteHandler: false, isJsxFile: false };

    function checkFunction(node: AsyncFunction): void {
      if (!isEligibleAsyncFunction(node, fileScope) || node.body?.type !== "BlockStatement") return;
      inspectBlockStatements(node.body.body, (awaitNode) => {
        context.report({ node: awaitNode, messageId: "sequentialWaterfall" });
      });
    }

    return {
      before() {
        const file = { filename: context.filename, cwd: context.cwd };
        if (
          isTestFile(file) ||
          isGeneratedFile(file, context.sourceCode.text) ||
          isScriptFile(file) ||
          hasClientOrServerDirective(context.sourceCode.ast)
        ) {
          return false;
        }
        const normalized = scopedFilename(file);
        const isRouteEntry = ROUTE_ENTRY_RE.test(normalized);
        const isRouteHandler = ROUTE_HANDLER_RE.test(normalized);
        const isJsxFile = JSX_FILE_RE.test(normalized);
        fileScope = { isRouteEntry, isRouteHandler, isJsxFile };
        return isRouteEntry || isRouteHandler || isJsxFile || context.sourceCode.text.includes("loader");
      },
      FunctionDeclaration: checkFunction,
      FunctionExpression: checkFunction,
      ArrowFunctionExpression: checkFunction,
    };
  },
});
