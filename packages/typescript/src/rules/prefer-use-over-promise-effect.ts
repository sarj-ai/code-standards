/**
 * @fileoverview prefer-use-over-promise-effect — unwrap streamed Promise props with React 19 use() instead of useEffect + useState.
 */

import { defineRule, type ESTree, type Node } from "../types.js";
import { forEachOwnAstChild, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";

const NAME = "prefer-use-over-promise-effect";
const EFFECT_HOOK_NAMES: ReadonlySet<string> = new Set(["useEffect", "useLayoutEffect"]);
const STATE_HOOK_NAMES: ReadonlySet<string> = new Set(["useState", "useReducer"]);
const PROMISE_COMBINATORS: ReadonlySet<string> = new Set(["all", "allSettled", "any", "race"]);

type FnNode = ESTree.Function | ESTree.ArrowFunctionExpression;

interface PropContext {
  readonly propNames: Set<string>;
  readonly propsObjectName: string | null;
  readonly setters: Set<string>;
}

function inspectComponent(node: FnNode, report: (target: Node) => void): void {
  if (node.body?.type !== "BlockStatement") return;
  const ctx = collectPropContext(node);
  if (ctx.setters.size === 0 || (ctx.propNames.size === 0 && ctx.propsObjectName === null)) return;

  for (const statement of node.body.body) {
    if (statement.type !== "ExpressionStatement") continue;
    const expr = unwrapExpression(statement.expression);
    if (expr.type !== "CallExpression" || !isEffectHookCall(expr)) continue;
    const callback = expr.arguments[0];
    if (callback === undefined) continue;
    const fn = unwrapExpression(callback);
    if ((fn.type !== "ArrowFunctionExpression" && fn.type !== "FunctionExpression") || fn.body === null) continue;
    const match = findPromiseEffectMatch(fn.body, ctx);
    if (match !== null) report(match);
  }
}

function collectPropContext(node: FnNode): PropContext {
  const { propNames, propsObjectName } = collectProps(node.params[0]);
  const setters = node.body?.type === "BlockStatement" ? collectStateSetters(node.body) : new Set<string>();
  return { propNames, propsObjectName, setters };
}

function collectProps(firstParam: ESTree.ParamPattern | undefined): {
  readonly propNames: Set<string>;
  readonly propsObjectName: string | null;
} {
  const propNames = new Set<string>();
  if (firstParam === undefined) return { propNames, propsObjectName: null };
  const param = firstParam.type === "AssignmentPattern" ? firstParam.left : firstParam;
  if (param.type === "Identifier") return { propNames, propsObjectName: param.name };
  if (param.type === "ObjectPattern") {
    for (const property of param.properties) {
      if (property.type === "Property") collectIdentifiers(property.value, propNames);
    }
  }
  return { propNames, propsObjectName: null };
}

function collectStateSetters(body: ESTree.BlockStatement): Set<string> {
  const setters = new Set<string>();
  for (const statement of body.body) {
    if (statement.type !== "VariableDeclaration") continue;
    for (const declarator of statement.declarations) {
      const setter = extractStateSetter(declarator);
      if (setter !== null) setters.add(setter);
    }
  }
  return setters;
}

function extractStateSetter(declarator: ESTree.VariableDeclarator): string | null {
  if (declarator.init === null || declarator.id.type !== "ArrayPattern") return null;
  const init = unwrapExpression(declarator.init);
  const setter = declarator.id.elements[1];
  const hookName = init.type === "CallExpression" ? callName(init) : null;
  if (hookName === null || !STATE_HOOK_NAMES.has(hookName) || setter?.type !== "Identifier") return null;
  return setter.name;
}

function findPromiseEffectMatch(effectBody: Node, ctx: PropContext): Node | null {
  let found: Node | null = null;

  function visit(node: Node): boolean {
    if (node.type === "CallExpression" && isPropThenCall(node, ctx) && containsSetterCall(node, ctx.setters)) {
      found = node;
      return true;
    }
    if (
      (node.type === "ArrowFunctionExpression" || node.type === "FunctionExpression" || node.type === "FunctionDeclaration") &&
      node.async &&
      node.body !== null &&
      awaitsPropDirectly(node.body, ctx) &&
      containsSetterCall(node.body, ctx.setters)
    ) {
      found = findDirectPropAwait(node.body, ctx) ?? node;
      return true;
    }
    return forEachOwnAstChild(node, visit, (key) => key !== "tokens" && key !== "comments");
  }

  visit(effectBody);
  return found;
}

function isPropThenCall(call: ESTree.CallExpression, ctx: PropContext): boolean {
  const callee = unwrapExpression(call.callee);
  if (
    callee.type !== "MemberExpression" ||
    callee.computed ||
    callee.property.type !== "Identifier" ||
    callee.property.name !== "then"
  ) {
    return false;
  }
  return isPropExpression(callee.object, ctx);
}

function awaitsPropDirectly(node: Node, ctx: PropContext): boolean {
  return findDirectPropAwait(node, ctx) !== null;
}

function findDirectPropAwait(node: Node, ctx: PropContext): ESTree.AwaitExpression | null {
  let match: ESTree.AwaitExpression | null = null;

  function visit(current: Node): boolean {
    if (current.type === "AwaitExpression" && isPropExpression(current.argument, ctx)) {
      match = current;
      return true;
    }
    return forEachOwnAstChild(current, visit, (key) => key !== "tokens" && key !== "comments");
  }

  visit(node);
  return match;
}

function isPropExpression(input: Node, ctx: PropContext): boolean {
  const node = unwrapExpression(input);
  if (node.type === "Identifier") return ctx.propNames.has(node.name);
  if (
    node.type === "MemberExpression" &&
    !node.computed &&
    ctx.propsObjectName !== null &&
    node.object.type === "Identifier" &&
    node.object.name === ctx.propsObjectName
  ) {
    return true;
  }
  return isPromiseCombinatorOfProps(node, ctx);
}

function isPromiseCombinatorOfProps(node: Node, ctx: PropContext): boolean {
  if (node.type !== "CallExpression") return false;
  const callee = unwrapExpression(node.callee);
  if (
    callee.type !== "MemberExpression" ||
    callee.computed ||
    callee.object.type !== "Identifier" ||
    callee.object.name !== "Promise" ||
    callee.property.type !== "Identifier"
  ) {
    return false;
  }
  const firstArg = node.arguments[0];
  if (firstArg === undefined || firstArg.type === "SpreadElement") return false;
  if (callee.property.name === "resolve") return isPropExpression(firstArg, ctx);
  if (!PROMISE_COMBINATORS.has(callee.property.name)) return false;
  const unwrappedArg = unwrapExpression(firstArg);
  if (unwrappedArg.type !== "ArrayExpression") return false;
  return unwrappedArg.elements.some(
    (element) => element !== null && element.type !== "SpreadElement" && isPropExpression(element, ctx),
  );
}

function containsSetterCall(node: Node, setters: ReadonlySet<string>): boolean {
  if (node.type === "CallExpression") {
    const callee = unwrapExpression(node.callee);
    const isDirectSetter = callee.type === "Identifier" && setters.has(callee.name);
    const isThenSetter =
      callee.type === "MemberExpression" &&
      !callee.computed &&
      callee.property.type === "Identifier" &&
      callee.property.name === "then" &&
      node.arguments[0]?.type === "Identifier" &&
      setters.has(node.arguments[0].name);
    if (isDirectSetter || isThenSetter) return true;
  }
  return forEachOwnAstChild(node, (child) => containsSetterCall(child, setters), (key) => key !== "tokens" && key !== "comments");
}

function collectIdentifiers(pattern: Node, out: Set<string>): void {
  if (pattern.type === "Identifier") {
    out.add(pattern.name);
    return;
  }
  if (pattern.type === "AssignmentPattern") {
    collectIdentifiers(pattern.left, out);
  }
}

function isEffectHookCall(call: ESTree.CallExpression): boolean {
  const name = callName(call);
  return name !== null && EFFECT_HOOK_NAMES.has(name);
}

function callName(call: ESTree.CallExpression): string | null {
  const callee = unwrapExpression(call.callee);
  if (callee.type === "Identifier") return callee.name;
  if (callee.type === "MemberExpression" && !callee.computed && callee.property.type === "Identifier") {
    return callee.property.name;
  }
  return null;
}

export default defineRule({
  meta: {
    type: "suggestion",
    docs: {
      description: "Unwrap streamed Promise props with React 19 use() instead of useEffect and useState.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      preferUseOverPromiseEffect:
        "Unwrap this Promise prop with React 19 `use(...)` inside a `<Suspense>` boundary instead of resolving it into `useState` inside an effect.",
    },
  },
  createOnce(context) {
    function checkFn(node: FnNode): void {
      inspectComponent(node, (target) => {
        context.report({ node: target, messageId: "preferUseOverPromiseEffect" });
      });
    }

    return {
      before() {
        const file = { filename: context.filename, cwd: context.cwd };
        if (isTestFile(file) || isGeneratedFile(file, context.sourceCode.text)) return false;
        const text = context.sourceCode.text;
        return (
          (text.includes("useState") || text.includes("useReducer")) &&
          (text.includes("useEffect") || text.includes("useLayoutEffect"))
        );
      },
      FunctionDeclaration: checkFn,
      FunctionExpression: checkFn,
      ArrowFunctionExpression: checkFn,
    };
  },
});
