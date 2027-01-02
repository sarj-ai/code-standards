/** @fileoverview no-unconsumed-fetch-body — consume, cancel, or hand off server `fetch()` response bodies before returning or throwing. */

import { defineRule, type ESTree, type Identifier, type Node, type ObjectPropertyNode, type SourceCode, type TsVariable } from "../types.js";
import { forEachAstChild, outerExpression, parentOf, unwrapChain, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { globalReceiver, nativeFetchReference } from "../utils/native-fetch-reference.js";
import { isGeneratedFile, isTestFile, scopedFilename } from "../utils/paths.js";
import { behindConstants, enclosingFunction, stableConstInitializer, typeOnlyReference } from "../utils/stable-value-binding.js";
import { findVariable, isUnshadowedGlobal, leadingText, scopedStaticString, staticPropertyName, staticValue } from "../utils/static-string.js";
import { type FnNode, hasUnsettledExit, type ResInfo } from "./_has-unsettled-exit.js";
import { hasDirective, hasServerBoundary } from "./_import-binding.js";

const NAME = "no-unconsumed-fetch-body";
const DESCRIPTION = "Consume, cancel, or hand off every server `fetch()` response body before returning or throwing.";
const CONSUMING: ReadonlySet<string> = new Set(["arrayBuffer", "blob", "bytes", "formData", "json", "text"]);
const BODY_METHODS: ReadonlySet<string> = new Set(["cancel", "getReader", "pipeThrough", "pipeTo", "tee", "values"]);
const META_PROPS: ReadonlySet<string> = new Set(["bodyUsed", "headers", "ok", "redirected", "status", "statusText", "type", "url"]);
const DOM_GLOBALS: ReadonlySet<string> = new Set([
  "BroadcastChannel", "FileReader", "HTMLElement", "IntersectionObserver", "MutationObserver", "ResizeObserver",
  "document", "history", "indexedDB", "localStorage", "location", "navigator", "requestAnimationFrame", "sessionStorage", "window",
]);
const HANDOFF_PARENTS: ReadonlySet<string> = new Set(["ArrayExpression", "ReturnStatement", "SpreadElement", "ThrowStatement", "YieldExpression"]);
const SERVER_PATH = /(?:^|\/)(?:app\/(?:.+\/)?(?:route\.[cm]?[jt]s|api\/)|middleware\.[cm]?[jt]s|worker\.[cm]?[jt]s|(?:src|lib)\/server\/)/u;
const CLIENT_PATH = /(?:^|\/)(?:components|hooks)\//u;
const WEB_APP_PATH = /(?:^|\/)apps\/(?:web|[^/]*-web)\//u;
const JSX_EXT = /\.[cm]?[jt]sx$/iu;
const SERVER_IMPORT = /^(?:next\/server|hono(?:\/|$)|fastify(?:\/|$)|node:|cloudflare:)/u;
const BROWSER_IMPORT = /^(?:react(?:-dom)?(?:\/|$)|next\/navigation(?:\/|$)|@tanstack\/react-query(?:\/|$)|swr(?:\/|$))/u;
const RELATIVE_HELPER = /^(?:appPath|basePath|prefixBasePath|withBase(?:Path)?)$/u;
const UPPER_SNAKE = /^[A-Z][A-Z0-9_]*$/u;
const STUB_NAME = /^(?:stub|doStub|durableObjectStub)$/iu;
const DO_ID_METHODS: ReadonlySet<string> = new Set(["idFromName", "idFromString", "newUniqueId"]);

type BoundResponse =
  | { readonly kind: "metaOnly" }
  | { readonly kind: "bound"; readonly variable: TsVariable | null; readonly pattern: ESTree.ObjectPattern | null; readonly bindStmt: ESTree.Statement; readonly bindNode: Node; readonly ownerFn: FnNode };

function outerChain(node: Node): Node {
  let cur = outerExpression(node);
  for (let p = parentOf(cur); p?.type === "ChainExpression"; p = parentOf(cur)) cur = outerExpression(p);
  return cur;
}

function hasBrowserApiSyntax(source: SourceCode): boolean {
  const { text, ast, visitorKeys } = source;
  if (!text.includes("import.meta") && !text.includes("createObjectURL")) return false;
  let found = false;
  const visit = (node: Node): boolean => {
    if (node.type === "MemberExpression") {
      const prop = staticPropertyName(node, source);
      const obj = unwrapExpression(node.object);
      const isImportMetaEnv = prop === "env" && obj.type === "MetaProperty" && obj.meta.name === "import";
      const isObjectUrl = prop === "createObjectURL" && obj.type === "Identifier" && obj.name === "URL" && isUnshadowedGlobal(source, obj);
      if (isImportMetaEnv || isObjectUrl) { found = true; return true; }
    }
    return forEachAstChild(node, visitorKeys, visit);
  };
  visit(ast);
  return found;
}

function isWorkerBindingFetch(callee: Node, source: SourceCode): boolean {
  const mem = unwrapExpression(callee);
  if (mem.type !== "MemberExpression" || staticPropertyName(mem, source) !== "fetch") return false;
  const recv = unwrapChain(mem.object);
  if (recv.type === "Identifier") return STUB_NAME.test(recv.name);
  if (isEnvBinding(recv, source)) return true;
  if (recv.type !== "CallExpression") return false;
  const getMem = unwrapExpression(recv.callee);
  if (getMem.type !== "MemberExpression" || staticPropertyName(getMem, source) !== "get") return false;
  if (isEnvBinding(unwrapChain(getMem.object), source)) return true;
  const first = recv.arguments[0];
  const idCall = first !== undefined && first.type !== "SpreadElement" ? unwrapChain(first) : null;
  const idCallee = idCall?.type === "CallExpression" ? unwrapExpression(idCall.callee) : null;
  return idCallee?.type === "MemberExpression" && DO_ID_METHODS.has(staticPropertyName(idCallee, source) ?? "");
}

function isEnvBinding(node: Node, source: SourceCode): boolean {
  if (node.type !== "MemberExpression") return false;
  const binding = staticPropertyName(node, source);
  if (binding === null || !UPPER_SNAKE.test(binding)) return false;
  const owner = unwrapChain(node.object);
  if (owner.type === "Identifier") return owner.name === "env";
  if (owner.type !== "MemberExpression") return false;
  return (owner.property.type === "PrivateIdentifier" && owner.property.name === "env") || staticPropertyName(owner, source) === "env";
}

function unwrapRequestArgs(call: ESTree.CallExpression, source: SourceCode): { readonly urlArg: Node | undefined; readonly initArgs: readonly (Node | undefined)[] } {
  let urlArg = call.arguments[0];
  const initArgs: (Node | undefined)[] = [call.arguments[1]];
  const seen = new Set<Node>();
  while (urlArg !== undefined && urlArg.type !== "SpreadElement") {
    const resolved = behindConstants(urlArg, source);
    if (seen.has(resolved) || resolved.type !== "NewExpression" || !isRequestCtor(resolved.callee, source)) break;
    seen.add(resolved);
    initArgs.unshift(resolved.arguments[1]);
    urlArg = resolved.arguments[0];
  }
  return { urlArg, initArgs };
}

function isRequestCtor(callee: Node, source: SourceCode): boolean {
  const ctor = unwrapExpression(callee);
  if (ctor.type === "Identifier") return ctor.name === "Request" && isUnshadowedGlobal(source, ctor);
  return ctor.type === "MemberExpression" && staticPropertyName(ctor, source) === "Request" && globalReceiver(ctor.object, source);
}

function readInitFacts(initArgs: readonly (Node | undefined)[], source: SourceCode): { readonly skip: boolean; readonly serverOnly: boolean } {
  const fields = new Map<string, Node>();
  for (const arg of initArgs) {
    if (arg !== undefined && arg.type !== "SpreadElement") collectFields(arg, source, fields, new Set());
  }
  const str = (k: string): string | null => { const v = fields.get(k); return v === undefined ? null : scopedStaticString(v, source); };
  const keepalive = fields.get("keepalive");
  const creds = str("credentials");
  const skip = str("method")?.toUpperCase() === "HEAD" || str("mode") === "no-cors" || creds === "same-origin" || creds === "include" ||
    (keepalive !== undefined && staticValue(behindConstants(keepalive, source))?.value === true);
  const headers = fields.get("headers");
  const hFields = new Map<string, Node>();
  if (headers !== undefined) collectFields(headers, source, hFields, new Set());
  const serverOnly = str("redirect") === "manual" || [...hFields.keys()].some((k) => k.toLowerCase() === "authorization");
  return { skip, serverOnly };
}

function collectFields(input: Node, source: SourceCode, fields: Map<string, Node>, seen: Set<Node>): void {
  const raw = unwrapExpression(input);
  const obj = unwrapExpression((raw.type === "Identifier" ? stableConstInitializer(source, raw)?.value : raw) ?? raw);
  if (obj.type !== "ObjectExpression" || seen.has(obj)) return;
  seen.add(obj);
  for (const prop of obj.properties) {
    if (prop.type === "SpreadElement") collectFields(prop.argument, source, fields, seen);
    else { const name = staticPropertyName(prop, source); if (name !== null) fields.set(name, prop.value); }
  }
}

function isBrowserUrl(arg: Node | undefined, source: SourceCode, seen = new Set<Node>()): boolean {
  if (arg === undefined || arg.type === "SpreadElement") return false;
  const resolved = behindConstants(arg, source);
  if (seen.has(resolved)) return false;
  seen.add(resolved);
  if (resolved.type === "ConditionalExpression") return isBrowserUrl(resolved.consequent, source, seen) || isBrowserUrl(resolved.alternate, source, seen);
  if (resolved.type === "LogicalExpression") return isBrowserUrl(resolved.left, source, seen) || isBrowserUrl(resolved.right, source, seen);
  const text = scopedStaticString(resolved, source) ?? leadingText(resolved);
  if (text.startsWith("/") || text.startsWith("blob:") || text.startsWith("data:")) return true;
  if (resolved.type !== "CallExpression") return false;
  const callee = unwrapExpression(resolved.callee);
  const name = callee.type === "Identifier" ? callee.name : callee.type === "MemberExpression" ? staticPropertyName(callee, source) : null;
  return name !== null && RELATIVE_HELPER.test(name);
}

function findBoundResponse(call: ESTree.CallExpression, source: SourceCode): BoundResponse | null {
  let expr = outerChain(call);
  const mem = parentOf(expr);
  if (mem?.type === "MemberExpression" && mem.object === expr && staticPropertyName(mem, source) === "catch") {
    const catchCall = parentOf(outerExpression(mem));
    if (catchCall?.type === "CallExpression" && catchCall.callee === outerExpression(mem)) expr = outerChain(catchCall);
  }
  const awaited = parentOf(expr);
  if (awaited?.type !== "AwaitExpression" || awaited.argument !== expr) return null;
  const val = outerExpression(awaited), p = parentOf(val);
  if (p?.type === "MemberExpression" && p.object === val) {
    const prop = staticPropertyName(p, source);
    return prop !== null && META_PROPS.has(prop) ? { kind: "metaOnly" } : null;
  }
  const ownerFn = enclosingFunction(call);
  if (p === null || ownerFn?.body?.type !== "BlockStatement") return null;
  return boundFromParent(p, val, ownerFn, source);
}

function boundFromParent(p: Node, val: Node, ownerFn: FnNode, source: SourceCode): BoundResponse | null {
  if (p.type === "VariableDeclarator" && p.init === val) return boundFromDeclarator(p, ownerFn, source);
  if (p.type === "AssignmentExpression" && p.operator === "=" && p.right === val && p.left.type === "Identifier") {
    const variable = findVariable(source.getScope(p.left), p.left.name), stmt = parentOf(outerExpression(p));
    const defNode = variable?.defs[0]?.node;
    return variable !== null && stmt?.type === "ExpressionStatement" && defNode !== undefined && enclosingFunction(defNode) === ownerFn
      ? { kind: "bound", variable, pattern: null, bindStmt: stmt, bindNode: p, ownerFn } : null;
  }
  return null;
}

function boundFromDeclarator(p: ESTree.VariableDeclarator, ownerFn: FnNode, source: SourceCode): BoundResponse | null {
  const decl = parentOf(p);
  if (decl?.type !== "VariableDeclaration") return null;
  if (p.id.type === "ObjectPattern") return { kind: "bound", variable: null, pattern: p.id, bindStmt: decl, bindNode: p, ownerFn };
  if (p.id.type !== "Identifier") return null;
  const variable = findVariable(source.getScope(p.id), p.id.name);
  return variable !== null ? { kind: "bound", variable, pattern: null, bindStmt: decl, bindNode: p, ownerFn } : null;
}

function valueHandoffNode(start: Node, source: SourceCode): Node | null {
  const { cur, p } = climbTransparent(start);
  if (p === null) return null;
  if (p.type === "VariableDeclarator" && p.init === cur) return cur;
  return isEscapeParent(p, cur, source) ? start : null;
}

function isClosureEscape(start: Node, source: SourceCode): boolean {
  const { cur, p } = climbTransparent(start);
  return p !== null && (isEscapeParent(p, cur, source) || (p.type === "CallExpression" && p.callee === cur));
}

function climbTransparent(start: Node): { readonly cur: Node; readonly p: Node | null } {
  let cur = start;
  let p = parentOf(cur);
  while (p !== null && isTransparentHandoffWrap(p, cur)) {
    cur = outerExpression(p);
    p = parentOf(cur);
  }
  return { cur, p };
}

function isEscapeParent(p: Node, cur: Node, source: SourceCode): boolean {
  if (HANDOFF_PARENTS.has(p.type)) return true;
  if (p.type === "CallExpression") return isHandoffCallArg(p, cur, source);
  if (p.type === "NewExpression") return p.arguments.includes(cur as ESTree.Argument);
  return (p.type === "Property" && p.value === cur) || (p.type === "AssignmentExpression" && p.right === cur) ||
    (p.type === "ArrowFunctionExpression" && p.body === cur);
}

function isTransparentHandoffWrap(p: Node, cur: Node): boolean {
  return p.type === "ChainExpression" || p.type === "AwaitExpression" ||
    (p.type === "LogicalExpression" && !(p.operator === "&&" && p.left === cur)) ||
    (p.type === "ConditionalExpression" && p.test !== cur) ||
    (p.type === "SequenceExpression" && p.expressions.at(-1) === cur);
}

function isHandoffCallArg(call: ESTree.CallExpression, cur: Node, source: SourceCode): boolean {
  if (!call.arguments.includes(cur as ESTree.Argument)) return false;
  const callee = unwrapExpression(call.callee);
  if (callee.type === "Identifier" && callee.name === "Boolean" && isUnshadowedGlobal(source, callee)) return false;
  if (callee.type === "MemberExpression") {
    const obj = unwrapExpression(callee.object);
    if (obj.type === "Identifier" && obj.name === "console" && isUnshadowedGlobal(source, obj)) return false;
  }
  return true;
}

function collectResInfo(
  bound: Extract<BoundResponse, { readonly kind: "bound" }>,
  source: SourceCode,
): ResInfo {
  const { variable, pattern, bindNode, bindStmt, ownerFn } = bound;
  const declScope = variable !== null ? variable.scope.block : parentOf(bindStmt) ?? ownerFn;
  const info: ResInfo = {
    declScope, resVars: new Set(variable !== null ? [variable] : []), bodyVars: new Set(), statusVars: new Set(), bodyUsedVars: new Set(),
    settling: new Set(), hasSettle: new Set(), hasOverwrite: new Set(), hasBindAncestors: new Set(),
  };
  const seenVars = new Set<TsVariable>(info.resVars);
  const queue: TsVariable[] = [...info.resVars];
  const overwrites = new Set<Node>();
  const addSettle = (node: Node): void => {
    const fn = enclosingFunction(node);
    if (fn === ownerFn) { info.settling.add(node); return; }
    let nested = fn;
    while (nested !== null && enclosingFunction(nested) !== ownerFn) nested = enclosingFunction(nested);
    if (nested !== null && isClosureEscape(outerChain(nested), source)) info.settling.add(nested);
  };
  const followBody = (id: Identifier): void => {
    const bv = findVariable(source.getScope(id), id.name);
    if (bv === null || seenVars.has(bv)) return;
    seenVars.add(bv); info.bodyVars.add(bv);
    for (const r of bv.references) if (!r.isWrite() && !typeOnlyReference(r)) classifyBody(r.identifier);
  };
  const classifyBody = (node: Node): void => {
    const direct = outerExpression(node), mem = parentOf(direct);
    if (mem?.type === "MemberExpression" && mem.object === direct) {
      const name = staticPropertyName(mem, source), call = parentOf(outerExpression(mem));
      if (call?.type === "CallExpression" && call.callee === outerExpression(mem) && (name === null || BODY_METHODS.has(name))) addSettle(outerChain(call));
      return;
    }
    const chained = outerChain(node), p = parentOf(chained);
    if (p?.type === "ForOfStatement" && p.right === chained) addSettle(p);
    else if (p?.type === "VariableDeclarator" && p.init === chained && p.id.type === "Identifier") followBody(p.id);
    else { const handoff = valueHandoffNode(chained, source); if (handoff !== null) addSettle(handoff); }
  };
  if (pattern !== null) classifyDestructure(pattern, bindNode, info, addSettle, followBody, source);
  for (const current of queue) {
    for (const ref of current.references) {
      if (typeOnlyReference(ref)) continue;
      if (ref.isWrite()) {
        const assign = parentOf(outerExpression(ref.identifier));
        if (current === variable && assign?.type === "AssignmentExpression" && assign.left === outerExpression(ref.identifier) && assign !== bindNode) overwrites.add(assign);
      } else {
        classifyResRef(ref.identifier, info, seenVars, queue, addSettle, followBody, classifyBody, source);
      }
    }
  }
  markAncestors(info.settling, ownerFn.body, info.hasSettle);
  markAncestors(overwrites, ownerFn.body, info.hasOverwrite);
  markAncestors(new Set([bindNode]), ownerFn.body, info.hasBindAncestors);
  return info;
}

function classifyResRef(
  id: Identifier, info: ResInfo, seenVars: Set<TsVariable>, queue: TsVariable[],
  addSettle: (n: Node) => void, followBody: (id: Identifier) => void, classifyBody: (n: Node) => void, source: SourceCode,
): void {
  const expr = outerExpression(id), p = parentOf(expr);
  if (p?.type === "MemberExpression" && p.object === expr) { classifyResMember(p, info, addSettle, classifyBody, source); return; }
  const chained = outerChain(id), outer = parentOf(chained);
  if (outer?.type === "VariableDeclarator" && outer.init === chained) {
    if (outer.id.type === "Identifier") {
      const alias = findVariable(source.getScope(outer.id), outer.id.name);
      if (alias !== null && !seenVars.has(alias)) { seenVars.add(alias); info.resVars.add(alias); queue.push(alias); }
    } else if (outer.id.type === "ObjectPattern") {
      classifyDestructure(outer.id, chained, info, addSettle, followBody, source);
    }
    return;
  }
  const handoff = valueHandoffNode(chained, source);
  if (handoff !== null) addSettle(handoff);
}

function classifyResMember(
  mem: ESTree.MemberExpression, info: ResInfo, addSettle: (n: Node) => void, classifyBody: (n: Node) => void, source: SourceCode,
): void {
  const prop = staticPropertyName(mem, source);
  if (prop === "body") { classifyBody(mem); return; }
  const call = parentOf(outerExpression(mem));
  if (call?.type === "CallExpression" && call.callee === outerExpression(mem)) {
    if (prop === null || CONSUMING.has(prop)) addSettle(outerChain(call));
    return;
  }
  if (prop === "status" || prop === "bodyUsed") {
    const decl = parentOf(outerChain(mem));
    if (decl?.type === "VariableDeclarator" && decl.init === outerChain(mem) && decl.id.type === "Identifier") {
      addPropAlias(decl.id, prop, info, source);
    }
  } else if (prop === "webSocket") addSettle(outerChain(mem));
}

function classifyDestructure(
  pattern: ESTree.ObjectPattern, init: Node, info: ResInfo, addSettle: (n: Node) => void, followBody: (id: Identifier) => void, source: SourceCode,
): void {
  for (const prop of pattern.properties) {
    if (prop.type === "RestElement") { addSettle(init); return; }
    const key = staticPropertyName(prop as ObjectPropertyNode, source);
    const target = patternTargetId(prop.value);
    if (key === "body" && target !== null) followBody(target);
    else if ((key === "status" || key === "bodyUsed") && target !== null) addPropAlias(target, key, info, source);
    else if (key === "webSocket") addSettle(init);
  }
}

function patternTargetId(value: Node): Identifier | null {
  if (value.type === "Identifier") return value;
  return value.type === "AssignmentPattern" && value.left.type === "Identifier" ? value.left : null;
}

function addPropAlias(id: Identifier, prop: "bodyUsed" | "status", info: ResInfo, source: SourceCode): void {
  const alias = findVariable(source.getScope(id), id.name);
  if (alias !== null) (prop === "status" ? info.statusVars : info.bodyUsedVars).add(alias);
}

function markAncestors(nodes: ReadonlySet<Node>, stop: Node | null, out: Set<Node>): void {
  for (const node of nodes) {
    for (let c: Node | null = node; c !== null && !out.has(c); c = c === stop ? null : parentOf(c)) out.add(c);
  }
}

export default defineRule({
  meta: {
    type: "problem",
    docs: { description: DESCRIPTION, url: docsUrl(NAME) },
    schema: [],
    messages: {
      unconsumed:
        "This `fetch()` response can leave the function on a path that never consumes, cancels, or hands off its body, holding the underlying connection open. Read the body, return or pass the response, or call `await res.body?.cancel()` on early exits.",
    },
  },
  createOnce(context) {
    let explicitServer = false;
    let isWebApp = false;
    return {
      before() {
        const { sourceCode } = context;
        const file = { filename: context.filename, cwd: context.cwd };
        if (!sourceCode.text.includes("fetch") || isTestFile(file) || isGeneratedFile(file, sourceCode.text) || JSX_EXT.test(context.filename)) return false;
        const scoped = scopedFilename(file);
        const isServerPath = SERVER_PATH.test(scoped);
        const hasDom = !isServerPath && ((sourceCode.scopeManager.globalScope?.through ?? []).some(({ identifier }) => DOM_GLOBALS.has(identifier.name)) ||
          hasBrowserApiSyntax(sourceCode) ||
          sourceCode.ast.body.some((s) => s.type === "ImportDeclaration" && s.importKind !== "type" && BROWSER_IMPORT.test(s.source.value)));
        if (CLIENT_PATH.test(scoped) || hasDirective(sourceCode.ast, "use client") || hasDom) return false;
        isWebApp = WEB_APP_PATH.test(scoped);
        explicitServer = isServerPath || hasServerBoundary(sourceCode.ast) || sourceCode.ast.body.some(
          (s) => s.type === "ImportDeclaration" && s.importKind !== "type" && SERVER_IMPORT.test(s.source.value),
        );
        return true;
      },
      CallExpression(node) {
        const { sourceCode } = context;
        const native = nativeFetchReference(node.callee, sourceCode);
        const workerBinding = !native && isWorkerBindingFetch(node.callee, sourceCode);
        if (!native && !workerBinding) return;
        const { urlArg, initArgs } = unwrapRequestArgs(node, sourceCode);
        const init = readInitFacts(initArgs, sourceCode);
        if (init.skip) return;
        const serverCall = explicitServer || init.serverOnly || workerBinding;
        if ((isWebApp && !serverCall) || (!serverCall && isBrowserUrl(urlArg, sourceCode))) return;
        const bound = findBoundResponse(node, sourceCode);
        if (bound === null) return;
        if (bound.kind === "metaOnly") { context.report({ node, messageId: "unconsumed" }); return; }
        const info = collectResInfo(bound, sourceCode);
        if (hasUnsettledExit(bound.bindStmt, bound.bindNode, bound.ownerFn, info, sourceCode)) {
          context.report({ node, messageId: "unconsumed" });
        }
      },
    };
  },
});
