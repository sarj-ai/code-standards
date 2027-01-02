/** @fileoverview no-unconsumed-fetch-body — consume, cancel, or hand off server `fetch()` response bodies before returning or throwing. */

import { defineRule, type ESTree, type Identifier, type Node, type ObjectPropertyNode, type SourceCode, type TsVariable } from "../types.js";
import { contains, forEachAstChild, isFunction, isNullish, outerExpression, parentOf, unwrapChain, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { globalReceiver, nativeFetchReference } from "../utils/native-fetch-reference.js";
import { isGeneratedFile, isTestFile, scopedFilename } from "../utils/paths.js";
import { behindConstants, enclosingFunction, localValue, stableConstInitializer, typeOnlyReference } from "../utils/stable-value-binding.js";
import { findVariable, isUnshadowedGlobal, leadingText, scopedStaticString, staticPropertyName, staticValue } from "../utils/static-string.js";
import { type BodyNode, type FnNode, hasUnsettledExit, type OwnerNode, type ResInfo } from "./_has-unsettled-exit.js";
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
const HANDOFF_PARENTS: ReadonlySet<string> = new Set([
  "ArrayExpression", "ExportDefaultDeclaration", "ExportNamedDeclaration", "ExportSpecifier",
  "ReturnStatement", "SpreadElement", "ThrowStatement", "YieldExpression",
]);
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
const SKIP_INIT_KEYS = ["method", "mode", "credentials", "keepalive"] as const;
const MAX_WRAPPER_DEPTH = 2;

type FetchKind = "none" | "native" | "server";
type ReturnKind = FetchKind | "nullish" | "self";

interface WrapperInfo {
  readonly kind: FetchKind;
  readonly urlParamIndex: number | null;
}

interface ReturnInfo {
  readonly kind: ReturnKind;
  readonly urlParamIndex: number | null;
}

const NO_WRAPPER: WrapperInfo = { kind: "none", urlParamIndex: null };
const NULLISH_RETURN: ReturnInfo = { kind: "nullish", urlParamIndex: null };
const SELF_RETURN: ReturnInfo = { kind: "self", urlParamIndex: null };

interface OwnerInfo {
  readonly node: OwnerNode;
  readonly body: BodyNode;
}

interface FileEnv {
  readonly explicitServer: boolean;
  readonly isWebApp: boolean;
  readonly wrappers: Map<FnNode, WrapperInfo>;
}

type BoundResponse =
  | { readonly kind: "metaOnly" }
  | { readonly kind: "bound"; readonly variable: TsVariable | null; readonly pattern: ESTree.ObjectPattern | null; readonly bindStmt: ESTree.Statement; readonly bindNode: Node; readonly owner: OwnerInfo };

function outerChain(node: Node): Node {
  let cur = outerExpression(node);
  for (let p = parentOf(cur); p?.type === "ChainExpression"; p = parentOf(cur)) cur = outerExpression(p);
  return cur;
}

function unwrapSettledChain(node: Node, source: SourceCode): Node {
  let expr = outerChain(node);
  for (;;) {
    const mem = parentOf(expr);
    if (mem?.type !== "MemberExpression" || mem.object !== expr) break;
    const method = staticPropertyName(mem, source);
    if (method !== "catch" && method !== "finally") break;
    const chainedCall = parentOf(outerExpression(mem));
    if (chainedCall?.type !== "CallExpression" || chainedCall.callee !== outerExpression(mem)) break;
    expr = outerChain(chainedCall);
  }
  return expr;
}

function hasBrowserApiSyntax(source: SourceCode): boolean {
  const { text, ast, visitorKeys } = source;
  if (!text.includes("import.meta") && !text.includes("createObjectURL")) return false;
  const stack: Node[] = [ast];
  while (stack.length > 0) {
    const node = stack.pop();
    if (node === undefined) break;
    if (node.type === "MemberExpression") {
      const prop = staticPropertyName(node, source);
      const obj = unwrapExpression(node.object);
      const isImportMetaEnv = prop === "env" && obj.type === "MetaProperty" && obj.meta.name === "import";
      const isObjectUrl = prop === "createObjectURL" && obj.type === "Identifier" && obj.name === "URL" && isUnshadowedGlobal(source, obj);
      if (isImportMetaEnv || isObjectUrl) return true;
    }
    forEachAstChild(node, visitorKeys, (child) => { stack.push(child); });
  }
  return false;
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

function readInitFacts(
  initArgs: readonly (Node | undefined)[],
  source: SourceCode,
  explicitServer: boolean,
): { readonly skip: boolean; readonly serverOnly: boolean } {
  const fields = new Map<string, Node>();
  for (const arg of initArgs) {
    if (arg !== undefined && arg.type !== "SpreadElement") collectFields(arg, source, fields, new Set());
  }
  const str = (k: string): string | null => { const v = fields.get(k); return v === undefined ? null : scopedStaticString(v, source); };
  const keepalive = fields.get("keepalive");
  const creds = str("credentials");
  const browserOnlyInit = !explicitServer && (creds === "same-origin" || creds === "include" ||
    (keepalive !== undefined && staticValue(behindConstants(keepalive, source))?.value === true));
  const skip = str("method")?.toUpperCase() === "HEAD" || str("mode") === "no-cors" || browserOnlyInit;
  const headers = fields.get("headers");
  const hFields = new Map<string, Node>();
  if (headers !== undefined) collectFields(headers, source, hFields, new Set());
  const serverOnly = str("redirect") === "manual" || [...hFields.keys()].some((k) => k.toLowerCase() === "authorization");
  return { skip, serverOnly };
}

function collectFields(input: Node, source: SourceCode, fields: Map<string, Node>, seen: Set<Node>): boolean {
  const raw = unwrapExpression(input);
  const obj = unwrapExpression((raw.type === "Identifier" ? stableConstInitializer(source, raw)?.value : raw) ?? raw);
  if (obj.type !== "ObjectExpression") return false;
  if (seen.has(obj)) return true;
  seen.add(obj);
  for (const prop of obj.properties) {
    if (prop.type === "SpreadElement") {
      if (!collectFields(prop.argument, source, fields, seen)) {
        for (const k of SKIP_INIT_KEYS) fields.delete(k);
      }
    } else {
      const name = staticPropertyName(prop, source);
      if (name !== null) fields.set(name, prop.value);
    }
  }
  return true;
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

function sameFileFetchWrapper(callee: Node, source: SourceCode, env: FileEnv): WrapperInfo {
  const id = unwrapExpression(callee);
  if (id.type !== "Identifier") return NO_WRAPPER;
  const fn = resolveLocalFn(id, source);
  return fn === null ? NO_WRAPPER : classifyFetchWrapper(fn, source, env, 0, new Set());
}

function resolveLocalFn(id: Identifier, source: SourceCode): FnNode | null {
  const val = localValue(source, id);
  if (val === null) return null;
  const unwrapped = unwrapExpression(val);
  return isFunction(unwrapped) ? unwrapped : null;
}

function classifyFetchWrapper(fn: FnNode, source: SourceCode, env: FileEnv, depth: number, visiting: Set<FnNode>): WrapperInfo {
  const cached = env.wrappers.get(fn);
  if (cached !== undefined) return cached;
  if (depth >= MAX_WRAPPER_DEPTH || visiting.has(fn) || fn.body == null) return NO_WRAPPER;
  visiting.add(fn);
  const returns = collectReturnExprs(fn, source);
  const varKinds = new Map<TsVariable, ReturnInfo>();
  let combined: ReturnInfo = NULLISH_RETURN;
  for (const expr of returns) {
    combined = combineReturnInfos(combined, classifyReturnExpr(expr, fn, source, env, depth, visiting, new Set(), varKinds));
    if (combined.kind === "none") break;
  }
  const result: WrapperInfo = combined.kind === "native" || combined.kind === "server"
    ? { kind: combined.kind, urlParamIndex: combined.urlParamIndex } : NO_WRAPPER;
  visiting.delete(fn);
  if (visiting.size === 0) env.wrappers.set(fn, result);
  return result;
}

function collectReturnExprs(fn: FnNode, source: SourceCode): readonly (Node | null)[] {
  if (fn.body == null) return [];
  if (fn.body.type !== "BlockStatement") return [fn.body];
  const returns: (Node | null)[] = [];
  const stack: Node[] = [...fn.body.body];
  while (stack.length > 0) {
    const node = stack.pop();
    if (node === undefined || isFunction(node)) continue;
    if (node.type === "ReturnStatement") { returns.push(node.argument); continue; }
    forEachAstChild(node, source.visitorKeys, (child) => { stack.push(child); });
  }
  return returns;
}

function combineReturnInfos(a: ReturnInfo, b: ReturnInfo): ReturnInfo {
  if (a.kind === "none" || b.kind === "none") return NO_WRAPPER;
  if (a.kind === "server" || b.kind === "server") return { kind: "server", urlParamIndex: null };
  if (a.kind === "native" && b.kind === "native") {
    return { kind: "native", urlParamIndex: a.urlParamIndex === b.urlParamIndex ? a.urlParamIndex : null };
  }
  if (a.kind === "native") return a;
  if (b.kind === "native") return b;
  return a.kind === "self" || b.kind === "self" ? SELF_RETURN : NULLISH_RETURN;
}

function classifyReturnExpr(
  expr: Node | null, fn: FnNode, source: SourceCode, env: FileEnv, depth: number, visiting: Set<FnNode>,
  seenVars: Set<TsVariable>, varKinds: Map<TsVariable, ReturnInfo>,
): ReturnInfo {
  if (expr === null || isNullish(expr)) return NULLISH_RETURN;
  const inner = unwrapPromiseExpr(expr, source);
  if (inner.type === "ConditionalExpression") {
    return combineReturnInfos(
      classifyReturnExpr(inner.consequent, fn, source, env, depth, visiting, seenVars, varKinds),
      classifyReturnExpr(inner.alternate, fn, source, env, depth, visiting, seenVars, varKinds),
    );
  }
  if (inner.type === "LogicalExpression" && (inner.operator === "??" || inner.operator === "||")) {
    return combineReturnInfos(
      classifyReturnExpr(inner.left, fn, source, env, depth, visiting, seenVars, varKinds),
      classifyReturnExpr(inner.right, fn, source, env, depth, visiting, seenVars, varKinds),
    );
  }
  if (inner.type === "CallExpression") return classifyInnerFetchCall(inner, fn, source, env, depth, visiting);
  if (inner.type === "Identifier") return classifyLocalResVar(inner, fn, source, env, depth, visiting, seenVars, varKinds);
  return NO_WRAPPER;
}

function unwrapPromiseExpr(node: Node, source: SourceCode): Node {
  let cur = unwrapChain(node);
  for (;;) {
    if (cur.type === "AwaitExpression") { cur = unwrapChain(cur.argument); continue; }
    if (cur.type === "CallExpression") {
      const callee = unwrapChain(cur.callee);
      if (callee.type === "MemberExpression") {
        const method = staticPropertyName(callee, source);
        if (method === "catch" || method === "finally") { cur = unwrapChain(callee.object); continue; }
      }
    }
    return cur;
  }
}

function classifyInnerFetchCall(
  call: ESTree.CallExpression, fn: FnNode, source: SourceCode, env: FileEnv, depth: number, visiting: Set<FnNode>,
): ReturnInfo {
  if (isWorkerBindingFetch(call.callee, source)) return { kind: "server", urlParamIndex: null };
  if (nativeFetchReference(call.callee, source)) {
    const { urlArg, initArgs } = unwrapRequestArgs(call, source);
    const init = readInitFacts(initArgs, source, env.explicitServer);
    if (init.skip) return NO_WRAPPER;
    const innerServer = env.explicitServer || init.serverOnly;
    if ((env.isWebApp && !innerServer) || (!innerServer && isBrowserUrl(urlArg, source))) return NO_WRAPPER;
    return innerServer ? { kind: "server", urlParamIndex: null } : { kind: "native", urlParamIndex: paramIndexOf(urlArg, fn, source) };
  }
  const id = unwrapExpression(call.callee);
  if (id.type !== "Identifier") return NO_WRAPPER;
  const target = resolveLocalFn(id, source);
  if (target === null) return NO_WRAPPER;
  if (target === fn) return SELF_RETURN;
  if (depth + 1 >= MAX_WRAPPER_DEPTH) return NO_WRAPPER;
  const sub = classifyFetchWrapper(target, source, env, depth + 1, visiting);
  if (sub.kind === "none") return NO_WRAPPER;
  const mapped = sub.urlParamIndex === null ? null : paramIndexOf(call.arguments[sub.urlParamIndex], fn, source);
  return { kind: sub.kind, urlParamIndex: mapped };
}

function paramIndexOf(arg: Node | undefined, fn: FnNode, source: SourceCode): number | null {
  if (arg === undefined || arg.type === "SpreadElement") return null;
  const resolved = behindConstants(arg, source);
  if (resolved.type !== "Identifier") return null;
  const v = findVariable(source.getScope(resolved), resolved.name);
  if (v === null) return null;
  for (let i = 0; i < fn.params.length; i++) {
    const p = fn.params[i];
    const id = p?.type === "AssignmentPattern" ? p.left : p;
    if (id?.type === "Identifier" && findVariable(source.getScope(id), id.name) === v) return i;
  }
  return null;
}

function classifyLocalResVar(
  id: Identifier, fn: FnNode, source: SourceCode, env: FileEnv, depth: number, visiting: Set<FnNode>,
  seenVars: Set<TsVariable>, varKinds: Map<TsVariable, ReturnInfo>,
): ReturnInfo {
  const v = findVariable(source.getScope(id), id.name);
  if (v === null || v.defs.length !== 1) return NO_WRAPPER;
  const cached = varKinds.get(v);
  if (cached !== undefined) return cached;
  if (seenVars.has(v)) return NO_WRAPPER;
  const def = v.defs[0]?.node;
  if (def?.type !== "VariableDeclarator" || def.id.type !== "Identifier" || !contains(fn, def)) return NO_WRAPPER;
  if (varSettledBeforeReturn(v, def, fn, source)) { varKinds.set(v, NO_WRAPPER); return NO_WRAPPER; }
  seenVars.add(v);
  let combined: ReturnInfo = NULLISH_RETURN;
  for (const ref of v.references) {
    if (!ref.isWrite()) continue;
    const rhs = writeRhs(ref.identifier);
    if (rhs === undefined) { combined = NO_WRAPPER; break; }
    combined = combineReturnInfos(combined, classifyReturnExpr(rhs, fn, source, env, depth, visiting, seenVars, varKinds));
    if (combined.kind === "none") break;
  }
  seenVars.delete(v);
  varKinds.set(v, combined);
  return combined;
}

function varSettledBeforeReturn(v: TsVariable, def: ESTree.VariableDeclarator, fn: FnNode, source: SourceCode): boolean {
  if (fn.body?.type !== "BlockStatement") return false;
  const decl = parentOf(def);
  if (def.init !== null && decl?.type === "VariableDeclaration") {
    const info = collectResInfo({ kind: "bound", variable: v, pattern: null, bindStmt: decl, bindNode: def, owner: { node: fn, body: fn.body } }, source, true);
    return !hasUnsettledExit(decl, def, fn.body, info, source);
  }
  const [only, extra] = v.references.filter((r) => r.isWrite() && r.init !== true);
  if (only === undefined || extra !== undefined) return false;
  const assign = parentOf(outerExpression(only.identifier));
  const stmt = assign?.type === "AssignmentExpression" ? parentOf(outerExpression(assign)) : null;
  if (assign?.type !== "AssignmentExpression" || stmt?.type !== "ExpressionStatement") return false;
  const info = collectResInfo({ kind: "bound", variable: v, pattern: null, bindStmt: stmt, bindNode: assign, owner: { node: fn, body: fn.body } }, source, true);
  return !hasUnsettledExit(stmt, assign, fn.body, info, source);
}

function writeRhs(id: Node): Node | null | undefined {
  const p = parentOf(id);
  if (p?.type === "VariableDeclarator" && p.id === id) return p.init;
  if (p?.type === "AssignmentExpression" && p.left === id && p.operator === "=") return p.right;
  return undefined;
}

function ownerFor(call: Node, source: SourceCode): OwnerInfo | null {
  const fn = enclosingFunction(call);
  if (fn === null) return { node: source.ast, body: source.ast };
  return fn.body?.type === "BlockStatement" ? { node: fn, body: fn.body } : null;
}

function findBoundResponse(call: ESTree.CallExpression, source: SourceCode): BoundResponse | null {
  const expr = unwrapSettledChain(call, source);
  const awaited = parentOf(expr);
  if (awaited?.type === "AwaitExpression" && awaited.argument === expr) {
    const val = outerExpression(awaited), p = parentOf(val);
    if (p?.type === "MemberExpression" && p.object === val) {
      const prop = staticPropertyName(p, source);
      return prop !== null && META_PROPS.has(prop) ? { kind: "metaOnly" } : null;
    }
    const owner = ownerFor(call, source);
    return p !== null && owner !== null ? boundFromParent(p, val, owner, source) : null;
  }
  return boundFromPromiseAll(expr, call, source);
}

function boundFromPromiseAll(expr: Node, call: ESTree.CallExpression, source: SourceCode): BoundResponse | null {
  const arr = parentOf(expr);
  if (arr?.type !== "ArrayExpression") return null;
  const idx = arr.elements.indexOf(expr as ESTree.Expression);
  if (idx < 0 || arr.elements.slice(0, idx).some((e) => e?.type === "SpreadElement")) return null;
  const arrExpr = outerExpression(arr);
  const allCall = parentOf(arrExpr);
  if (allCall?.type !== "CallExpression" || allCall.arguments[0] !== arrExpr || !isPromiseAll(allCall.callee, source)) return null;
  const allExpr = unwrapSettledChain(allCall, source);
  const awaited = parentOf(allExpr);
  if (awaited?.type !== "AwaitExpression" || awaited.argument !== allExpr) return null;
  const val = outerExpression(awaited), p = parentOf(val), owner = ownerFor(call, source);
  if (p === null || owner === null) return null;
  if (p.type === "VariableDeclarator" && p.init === val && p.id.type === "ArrayPattern") {
    const decl = parentOf(p);
    if (decl?.type !== "VariableDeclaration" || parentOf(decl)?.type === "ExportNamedDeclaration") return null;
    return boundFromPatternElement(p.id.elements[idx], decl, p, owner, source);
  }
  if (p.type === "AssignmentExpression" && p.operator === "=" && p.right === val && p.left.type === "ArrayPattern") {
    const elem = p.left.elements[idx];
    const target = elem?.type === "AssignmentPattern" ? elem.left : elem;
    return target?.type === "Identifier" ? boundFromAssignedId(target, p, owner, source) : null;
  }
  return null;
}

function isPromiseAll(callee: Node, source: SourceCode): boolean {
  const mem = unwrapExpression(callee);
  if (mem.type !== "MemberExpression" || staticPropertyName(mem, source) !== "all") return false;
  const obj = unwrapExpression(mem.object);
  if (obj.type === "Identifier") return obj.name === "Promise" && isUnshadowedGlobal(source, obj);
  return obj.type === "MemberExpression" && staticPropertyName(obj, source) === "Promise" && globalReceiver(obj.object, source);
}

function boundFromPatternElement(
  elem: ESTree.ArrayPattern["elements"][number] | undefined,
  bindStmt: ESTree.VariableDeclaration,
  bindNode: ESTree.VariableDeclarator,
  owner: OwnerInfo,
  source: SourceCode,
): BoundResponse | null {
  if (elem == null || elem.type === "RestElement") return null;
  const target = elem.type === "AssignmentPattern" ? elem.left : elem;
  if (target.type === "ObjectPattern") return { kind: "bound", variable: null, pattern: target, bindStmt, bindNode, owner };
  if (target.type !== "Identifier") return null;
  const variable = findVariable(source.getScope(target), target.name);
  return variable !== null ? { kind: "bound", variable, pattern: null, bindStmt, bindNode, owner } : null;
}

function boundFromParent(p: Node, val: Node, owner: OwnerInfo, source: SourceCode): BoundResponse | null {
  if (p.type === "VariableDeclarator" && p.init === val) return boundFromDeclarator(p, owner, source);
  if (p.type === "AssignmentExpression" && p.operator === "=" && p.right === val && p.left.type === "Identifier") {
    return boundFromAssignedId(p.left, p, owner, source);
  }
  return null;
}

function boundFromAssignedId(target: Identifier, assign: ESTree.AssignmentExpression, owner: OwnerInfo, source: SourceCode): BoundResponse | null {
  const variable = findVariable(source.getScope(target), target.name), stmt = parentOf(outerExpression(assign));
  const defNode = variable?.defs[0]?.node;
  const defOwner: OwnerNode | null = defNode === undefined ? null : (enclosingFunction(defNode) ?? source.ast);
  return variable !== null && stmt?.type === "ExpressionStatement" && defOwner === owner.node
    ? { kind: "bound", variable, pattern: null, bindStmt: stmt, bindNode: assign, owner } : null;
}

function boundFromDeclarator(p: ESTree.VariableDeclarator, owner: OwnerInfo, source: SourceCode): BoundResponse | null {
  const decl = parentOf(p);
  if (decl?.type !== "VariableDeclaration" || parentOf(decl)?.type === "ExportNamedDeclaration") return null;
  if (p.id.type === "ObjectPattern") return { kind: "bound", variable: null, pattern: p.id, bindStmt: decl, bindNode: p, owner };
  if (p.id.type !== "Identifier") return null;
  const variable = findVariable(source.getScope(p.id), p.id.name);
  return variable !== null ? { kind: "bound", variable, pattern: null, bindStmt: decl, bindNode: p, owner } : null;
}

function valueHandoffNode(start: Node, source: SourceCode, ignoreReturn: boolean): Node | null {
  const { cur, p } = climbTransparent(start);
  if (p === null || (ignoreReturn && p.type === "ReturnStatement")) return null;
  if (p.type === "VariableDeclarator" && p.init === cur) return cur;
  return isEscapeParent(p, cur, source) ? start : null;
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
  ignoreReturn = false,
): ResInfo {
  const { variable, pattern, bindNode, bindStmt, owner } = bound;
  const declScope = variable !== null ? variable.scope.block : parentOf(bindStmt) ?? owner.body;
  const info: ResInfo = {
    declScope, resVars: new Set(variable !== null ? [variable] : []), bodyVars: new Set(), statusVars: new Set(), bodyUsedVars: new Set(),
    settling: new Set(), hasSettle: new Set(), hasOverwrite: new Set(), hasBindAncestors: new Set(),
    noBodyTrue: new Map(), noBodyFalse: new Map(),
  };
  const seenVars = new Set<TsVariable>(info.resVars);
  const queue: TsVariable[] = [...info.resVars];
  const bodyQueue: TsVariable[] = [];
  const overwrites = new Set<Node>();
  const addSettle = (node: Node): void => { recordSettle(node, owner.node, info.settling, source); };
  const followBody = (id: Identifier): void => {
    const bv = findVariable(source.getScope(id), id.name);
    if (bv === null || seenVars.has(bv)) return;
    seenVars.add(bv); info.bodyVars.add(bv); bodyQueue.push(bv);
  };
  const onBody = (node: Node): void => { classifyBodyUse(node, addSettle, followBody, source, ignoreReturn); };
  if (pattern !== null) classifyDestructure(pattern, bindNode, info, addSettle, followBody, source);
  for (const current of queue) {
    for (const ref of current.references) {
      if (typeOnlyReference(ref)) continue;
      if (ref.isWrite()) recordOverwrite(current, variable, ref.identifier, bindNode, overwrites);
      else classifyResRef(ref.identifier, info, seenVars, queue, addSettle, followBody, onBody, source, ignoreReturn);
    }
  }
  for (const bv of bodyQueue) {
    for (const r of bv.references) if (!r.isWrite() && !typeOnlyReference(r)) onBody(r.identifier);
  }
  markAncestors(info.settling, owner.body, info.hasSettle);
  markAncestors(overwrites, owner.body, info.hasOverwrite);
  markAncestors(new Set([bindNode]), owner.body, info.hasBindAncestors);
  return info;
}

function classifyBodyUse(
  node: Node, addSettle: (n: Node) => void, followBody: (id: Identifier) => void, source: SourceCode, ignoreReturn: boolean,
): void {
  const direct = outerExpression(node), mem = parentOf(direct);
  if (mem?.type === "MemberExpression" && mem.object === direct) {
    const name = staticPropertyName(mem, source), call = parentOf(outerExpression(mem));
    if (call?.type === "CallExpression" && call.callee === outerExpression(mem) && (name === null || BODY_METHODS.has(name))) addSettle(outerChain(call));
    return;
  }
  const chained = outerChain(node), p = parentOf(chained);
  if (p?.type === "ForOfStatement" && p.right === chained) addSettle(p);
  else if (p?.type === "VariableDeclarator" && p.init === chained && p.id.type === "Identifier") {
    const varDecl = parentOf(p);
    if (varDecl !== null && parentOf(varDecl)?.type === "ExportNamedDeclaration") addSettle(chained);
    else followBody(p.id);
  } else { const handoff = valueHandoffNode(chained, source, ignoreReturn); if (handoff !== null) addSettle(handoff); }
}

function recordOverwrite(current: TsVariable, boundVar: TsVariable | null, id: Identifier, bindNode: Node, overwrites: Set<Node>): void {
  if (current !== boundVar) return;
  const assign = parentOf(outerExpression(id));
  if (assign?.type === "AssignmentExpression" && assign.left === outerExpression(id) && assign !== bindNode) overwrites.add(assign);
}

function recordSettle(node: Node, ownerNode: OwnerNode, settling: Set<Node>, source: SourceCode): void {
  const fn = enclosingFunction(node);
  const nodeOwner: OwnerNode = fn ?? source.ast;
  if (nodeOwner === ownerNode) { settling.add(node); return; }
  let nested = fn;
  while (nested !== null && (enclosingFunction(nested) ?? source.ast) !== ownerNode) nested = enclosingFunction(nested);
  if (nested === null) return;
  if (isClosureEscape(outerChain(nested), source)) { settling.add(nested); return; }
  if (!isInlineIife(outerChain(nested))) return;
  if (fn === nested) { settling.add(node); return; }
  let inner = fn;
  while (inner !== null && enclosingFunction(inner) !== nested) inner = enclosingFunction(inner);
  if (inner !== null && isClosureEscape(outerChain(inner), source)) settling.add(inner);
}

function isClosureEscape(start: Node, source: SourceCode): boolean {
  const { cur, p } = climbTransparent(start);
  return p !== null && isEscapeParent(p, cur, source);
}

function isInlineIife(start: Node): boolean {
  const { cur, p } = climbTransparent(start);
  return p !== null && p.type === "CallExpression" && p.callee === cur;
}

function classifyResRef(
  id: Identifier, info: ResInfo, seenVars: Set<TsVariable>, queue: TsVariable[],
  addSettle: (n: Node) => void, followBody: (id: Identifier) => void, classifyBody: (n: Node) => void, source: SourceCode, ignoreReturn: boolean,
): void {
  const expr = outerExpression(id), p = parentOf(expr);
  if (p?.type === "MemberExpression" && p.object === expr) { classifyResMember(p, info, addSettle, classifyBody, source); return; }
  const chained = outerChain(id), outer = parentOf(chained);
  if (outer?.type === "VariableDeclarator" && outer.init === chained) {
    const varDecl = parentOf(outer);
    if (varDecl !== null && parentOf(varDecl)?.type === "ExportNamedDeclaration") { addSettle(chained); return; }
    if (outer.id.type === "Identifier") {
      const alias = findVariable(source.getScope(outer.id), outer.id.name);
      if (alias !== null && !seenVars.has(alias)) { seenVars.add(alias); info.resVars.add(alias); queue.push(alias); }
    } else if (outer.id.type === "ObjectPattern") {
      classifyDestructure(outer.id, chained, info, addSettle, followBody, source);
    }
    return;
  }
  const handoff = valueHandoffNode(chained, source, ignoreReturn);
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

function markAncestors(nodes: ReadonlySet<Node>, stop: Node, out: Set<Node>): void {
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
    let fileEnv: FileEnv = { explicitServer: false, isWebApp: false, wrappers: new Map() };
    return {
      before() {
        const { sourceCode } = context;
        const file = { filename: context.filename, cwd: context.cwd };
        if (!sourceCode.text.includes("fetch") || isTestFile(file) || isGeneratedFile(file, sourceCode.text) || JSX_EXT.test(context.filename)) return false;
        const scoped = scopedFilename(file);
        const isServerPath = SERVER_PATH.test(scoped);
        const explicitServer = isServerPath || hasServerBoundary(sourceCode.ast) || sourceCode.ast.body.some(
          (s) => s.type === "ImportDeclaration" && s.importKind !== "type" && SERVER_IMPORT.test(s.source.value),
        );
        const hasDom = !explicitServer && ((sourceCode.scopeManager.globalScope?.through ?? []).some(({ identifier }) => DOM_GLOBALS.has(identifier.name)) ||
          hasBrowserApiSyntax(sourceCode) ||
          sourceCode.ast.body.some((s) => s.type === "ImportDeclaration" && s.importKind !== "type" && BROWSER_IMPORT.test(s.source.value)));
        if (CLIENT_PATH.test(scoped) || hasDirective(sourceCode.ast, "use client") || hasDom) return false;
        fileEnv = { explicitServer, isWebApp: WEB_APP_PATH.test(scoped), wrappers: new Map() };
        return true;
      },
      CallExpression(node) {
        const { sourceCode } = context;
        const native = nativeFetchReference(node.callee, sourceCode);
        const workerBinding = !native && isWorkerBindingFetch(node.callee, sourceCode);
        const wrapper = !native && !workerBinding ? sameFileFetchWrapper(node.callee, sourceCode, fileEnv) : NO_WRAPPER;
        if (!native && !workerBinding && wrapper.kind === "none") return;
        const { urlArg, initArgs } = unwrapRequestArgs(node, sourceCode);
        const init = readInitFacts(initArgs, sourceCode, fileEnv.explicitServer);
        if (init.skip) return;
        const serverCall = fileEnv.explicitServer || init.serverOnly || workerBinding || wrapper.kind === "server";
        const checkUrl = wrapper.kind === "none" ? urlArg : wrapper.urlParamIndex !== null ? node.arguments[wrapper.urlParamIndex] : undefined;
        if ((fileEnv.isWebApp && !serverCall) || (!serverCall && isBrowserUrl(checkUrl, sourceCode))) return;
        const bound = findBoundResponse(node, sourceCode);
        if (bound === null) return;
        if (bound.kind === "metaOnly") { context.report({ node, messageId: "unconsumed" }); return; }
        const info = collectResInfo(bound, sourceCode);
        if (hasUnsettledExit(bound.bindStmt, bound.bindNode, bound.owner.body, info, sourceCode)) {
          context.report({ node, messageId: "unconsumed" });
        }
      },
    };
  },
});
