/**
 * @fileoverview no-credential-in-browser-storage — credentials stay out of script-readable browser storage.
 *
 * Enforces that credential-named keys are not written to `localStorage`,
 * `sessionStorage`, `document.cookie`, or the ambient browser `cookieStore`
 * API (excluding shadowed local/server bindings such as Next.js `cookies()`).
 */

import { defineRule, type ESTree, type Identifier, type Node, type SourceCode, type TsVariable } from "../types.js";
import { outerExpression, parentOf, unwrapChain, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile } from "../utils/paths.js";
import { isAuthSecretName, tokenize } from "../utils/secret-names.js";
import { behindConstants, stableConstInitializer, stableValueBinding, writtenMember } from "../utils/stable-value-binding.js";
import { findVariable, isUnshadowedGlobal, scopedStaticString, staticPropertyName, staticValue } from "../utils/static-string.js";

const NAME = "no-credential-in-browser-storage";
const STORAGE_NAMES: ReadonlySet<string> = new Set(["localStorage", "sessionStorage"]);
/** Words that make a token-named key pagination, expiry or hint metadata rather than the credential. */
const METADATA_WORDS: ReadonlySet<string> = new Set(["page", "cursor", "next", "hint", "expires", "expiry", "expiration"]);
const GLOBAL_OBJECTS: ReadonlySet<string> = new Set(["window", "globalThis", "self"]);
const MAX_OBJECT_SPREAD_DEPTH = 4;
const MAX_OBJECT_ALIAS_HOPS = 8;

type BrowserGlobalKind = "storage" | "document" | "cookieStore" | "globalObject";

export default defineRule({
  meta: {
    type: "problem",
    docs: {
      description: "Do not write credential-named values to browser storage or script-readable cookies.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      noCredentialInBrowserStorage:
        "`{{key}}` names a credential written to script-readable browser storage. Keep it in an httpOnly cookie set by the server or in memory.",
    },
  },
  createOnce(context) {
    let sourceCode: SourceCode;
    const report = (node: Node, key: string | null): void => {
      if (key !== null && isAuthSecretName(key) && !tokenize(key).some((word) => METADATA_WORDS.has(word))) {
        context.report({ node, messageId: "noCredentialInBrowserStorage", data: { key } });
      }
    };
    return {
      before(): boolean | void {
        sourceCode = context.sourceCode;
        const text = sourceCode.text;
        if (
          isGeneratedFile({ filename: context.filename, cwd: context.cwd }, text) ||
          (!text.includes("localStorage") && !text.includes("sessionStorage") && !text.includes("cookie"))
        ) {
          return false;
        }
      },
      CallExpression(node: ESTree.CallExpression): void {
        const callee = unwrapChain(node.callee);
        if (callee.type !== "MemberExpression") return;
        const method = staticPropertyName(callee, sourceCode);
        if (method === "setItem") {
          if (resolveGlobalKind(sourceCode, callee.object) !== "storage") return;
          const [key, value] = node.arguments;
          if (value !== undefined && scopedStaticString(value, sourceCode) === "") return;
          if (key !== undefined) report(node, scopedStaticString(key, sourceCode));
          return;
        }
        if (method === "set") {
          const receiverKind = resolveGlobalKind(sourceCode, callee.object);
          if (receiverKind === "cookieStore") {
            checkCookieStoreSet(node, sourceCode, report);
            return;
          }
          if (isUnshadowedBuiltin(sourceCode, callee.object, "Reflect")) {
            checkReflectSet(node, sourceCode, report);
          }
          return;
        }
        if (method === "assign" && isUnshadowedBuiltin(sourceCode, callee.object, "Object")) {
          checkObjectAssign(node, sourceCode, report);
        }
      },
      AssignmentExpression(node: ESTree.AssignmentExpression): void {
        const target = unwrapChain(node.left);
        if (target.type !== "MemberExpression") return;
        const receiverKind = resolveGlobalKind(sourceCode, target.object);
        if (receiverKind === "storage") {
          if (node.operator === "=" && scopedStaticString(node.right, sourceCode) === "") return;
          report(node, storedPropertyKey(sourceCode, target));
          return;
        }
        if (staticPropertyName(target, sourceCode) === "cookie" && receiverKind === "document") {
          if (node.operator === "=" && clearsCookie(node.right, sourceCode)) return;
          report(node, cookieName(node.right, sourceCode));
        }
      },
    };
  },
});

function checkCookieStoreSet(
  node: ESTree.CallExpression,
  sourceCode: SourceCode,
  report: (target: Node, key: string | null) => void,
): void {
  const [first, second] = node.arguments;
  if (first === undefined) return;
  if (second !== undefined) {
    if (scopedStaticString(second, sourceCode) === "") return;
    report(node, scopedStaticString(first, sourceCode));
    return;
  }
  const options = resolveImmutableObject(first, sourceCode);
  if (options === null) return;
  const parsed: CookieStoreOptions = { name: null, value: null, expires: null };
  collectCookieStoreOptions(options, sourceCode, parsed, 0);
  if (
    parsed.name === null ||
    (parsed.value !== null && scopedStaticString(parsed.value, sourceCode) === "") ||
    (parsed.expires !== null && isNonPositiveCookieExpiry(parsed.expires, sourceCode))
  ) {
    return;
  }
  report(node, scopedStaticString(parsed.name, sourceCode));
}

interface CookieStoreOptions {
  name: Node | null;
  value: Node | null;
  expires: Node | null;
}

function collectCookieStoreOptions(
  object: ESTree.ObjectExpression,
  sourceCode: SourceCode,
  target: CookieStoreOptions,
  depth: number,
): void {
  if (depth > MAX_OBJECT_SPREAD_DEPTH) {
    target.value = null;
    target.expires = null;
    return;
  }
  for (const property of object.properties) {
    if (property.type === "SpreadElement") {
      applyCookieStoreSpread(target, property.argument, sourceCode, depth);
      continue;
    }
    if (property.kind !== "init") continue;
    switch (staticPropertyName(property, sourceCode)) {
      case "name":
        target.name = property.value;
        break;
      case "value":
        target.value = property.value;
        break;
      case "expires":
        target.expires = property.value;
        break;
      default:
        break;
    }
  }
}

function applyCookieStoreSpread(
  target: CookieStoreOptions,
  argument: Node,
  sourceCode: SourceCode,
  depth: number,
): void {
  const spread = resolveImmutableObject(argument, sourceCode);
  if (spread !== null) {
    collectCookieStoreOptions(spread, sourceCode, target, depth + 1);
    return;
  }
  target.value = null;
  target.expires = null;
}

function isNonPositiveCookieExpiry(node: Node, sourceCode: SourceCode): boolean {
  const resolved = behindConstants(node, sourceCode);
  const evaluated = staticValue(resolved);
  if (evaluated !== null && typeof evaluated.value === "number") {
    return Number.isFinite(evaluated.value) && evaluated.value <= 0;
  }
  const value = unwrapExpression(resolved);
  if (
    value.type !== "NewExpression" ||
    value.callee.type !== "Identifier" ||
    value.callee.name !== "Date" ||
    !isUnshadowedGlobal(sourceCode, value.callee)
  ) {
    return false;
  }
  const [only, extra] = value.arguments;
  if (only === undefined || extra !== undefined || only.type === "SpreadElement") return false;
  const argVal = staticValue(behindConstants(only, sourceCode));
  return argVal !== null && typeof argVal.value === "number" && Number.isFinite(argVal.value) && argVal.value <= 0;
}

function checkReflectSet(
  node: ESTree.CallExpression,
  sourceCode: SourceCode,
  report: (target: Node, key: string | null) => void,
): void {
  const [target, key, value] = node.arguments;
  if (target === undefined || key === undefined) return;
  const receiverKind = resolveGlobalKind(sourceCode, target);
  if (receiverKind === "storage") {
    if (value !== undefined && scopedStaticString(value, sourceCode) === "") return;
    report(node, scopedStaticString(key, sourceCode));
    return;
  }
  if (receiverKind === "document" && scopedStaticString(key, sourceCode) === "cookie" && value !== undefined) {
    if (clearsCookie(value, sourceCode)) return;
    report(node, cookieName(value, sourceCode));
  }
}

interface AssignedEntry {
  readonly reportNode: Node;
  readonly value: Node;
}

function checkObjectAssign(
  node: ESTree.CallExpression,
  sourceCode: SourceCode,
  report: (target: Node, key: string | null) => void,
): void {
  const [target, ...sources] = node.arguments;
  if (target === undefined) return;
  const receiverKind = resolveGlobalKind(sourceCode, target);
  if (receiverKind !== "storage" && receiverKind !== "document") return;
  for (const source of sources) {
    if (source.type === "SpreadElement") continue;
    const resolved = resolveImmutableObject(source, sourceCode);
    if (resolved === null) continue;
    const entries = new Map<string, AssignedEntry>();
    const inline = unwrapChain(source) === resolved;
    collectObjectEntries(resolved, sourceCode, entries, inline ? null : node, 0);
    reportAssignedEntries(entries, receiverKind, sourceCode, report);
  }
}

function collectObjectEntries(
  object: ESTree.ObjectExpression,
  sourceCode: SourceCode,
  entries: Map<string, AssignedEntry>,
  fallbackReportNode: Node | null,
  depth: number,
): void {
  if (depth > MAX_OBJECT_SPREAD_DEPTH) return;
  for (const property of object.properties) {
    if (property.type === "SpreadElement") {
      const spread = resolveImmutableObject(property.argument, sourceCode);
      if (spread !== null) {
        collectObjectEntries(spread, sourceCode, entries, fallbackReportNode ?? property, depth + 1);
      }
      continue;
    }
    const key = staticPropertyName(property, sourceCode);
    if (key === null) continue;
    if (property.kind !== "init") {
      entries.delete(key);
      continue;
    }
    entries.set(key, { reportNode: fallbackReportNode ?? property, value: property.value });
  }
}

function reportAssignedEntries(
  entries: ReadonlyMap<string, AssignedEntry>,
  receiverKind: "storage" | "document",
  sourceCode: SourceCode,
  report: (target: Node, key: string | null) => void,
): void {
  if (receiverKind === "document") {
    const cookieEntry = entries.get("cookie");
    if (cookieEntry !== undefined && !clearsCookie(cookieEntry.value, sourceCode)) {
      report(cookieEntry.reportNode, cookieName(cookieEntry.value, sourceCode));
    }
    return;
  }
  for (const [key, entry] of entries) {
    if (scopedStaticString(entry.value, sourceCode) === "") continue;
    report(entry.reportNode, key);
  }
}

function resolveImmutableObject(node: Node, sourceCode: SourceCode): ESTree.ObjectExpression | null {
  let current = unwrapChain(node);
  for (let hop = 0; current.type === "Identifier" && hop < MAX_OBJECT_ALIAS_HOPS; hop += 1) {
    const initial = stableConstInitializer(sourceCode, current);
    if (initial === null || isMutatedObjectVariable(sourceCode, initial.variable)) return null;
    current = unwrapChain(initial.value);
  }
  return current.type === "ObjectExpression" ? current : null;
}

function isMutatedObjectVariable(sourceCode: SourceCode, variable: TsVariable): boolean {
  return variable.references.some(({ identifier }) => {
    const use = outerExpression(identifier);
    const parent = parentOf(use);
    if (parent?.type === "MemberExpression" && parent.object === use) {
      return writtenMember(parent);
    }
    if (parent?.type === "CallExpression" && parent.arguments[0] === use) {
      return isObjectMutationCall(sourceCode, parent);
    }
    return false;
  });
}

function isObjectMutationCall(sourceCode: SourceCode, call: ESTree.CallExpression): boolean {
  const callee = unwrapChain(call.callee);
  if (callee.type !== "MemberExpression") return false;
  const method = staticPropertyName(callee, sourceCode);
  if (method === "assign" || method === "defineProperty" || method === "defineProperties") {
    return isUnshadowedBuiltin(sourceCode, callee.object, "Object");
  }
  if (method === "set" || method === "deleteProperty" || method === "defineProperty") {
    return isUnshadowedBuiltin(sourceCode, callee.object, "Reflect");
  }
  return false;
}

function isUnshadowedBuiltin(sourceCode: SourceCode, node: Node, builtinName: string): boolean {
  const value = unwrapChain(node);
  if (value.type === "Identifier") {
    return value.name === builtinName && isUnshadowedGlobal(sourceCode, value);
  }
  return (
    value.type === "MemberExpression" &&
    resolveGlobalKind(sourceCode, value.object) === "globalObject" &&
    staticPropertyName(value, sourceCode) === builtinName
  );
}

function globalKindForName(name: string): BrowserGlobalKind | null {
  if (STORAGE_NAMES.has(name)) return "storage";
  if (name === "document") return "document";
  if (name === "cookieStore") return "cookieStore";
  if (GLOBAL_OBJECTS.has(name)) return "globalObject";
  return null;
}

function resolveGlobalKind(
  sourceCode: SourceCode,
  node: Node,
  seen: ReadonlySet<TsVariable> = new Set(),
): BrowserGlobalKind | null {
  const value = unwrapChain(node);
  if (value.type === "Identifier") {
    if (isUnshadowedGlobal(sourceCode, value)) return globalKindForName(value.name);
    return resolveLocalGlobalAlias(sourceCode, value, seen);
  }
  if (value.type === "MemberExpression") {
    if (resolveGlobalKind(sourceCode, value.object, seen) !== "globalObject") return null;
    const prop = staticPropertyName(value, sourceCode);
    return prop === null ? null : globalKindForName(prop);
  }
  if (value.type === "ConditionalExpression") {
    const left = resolveGlobalKind(sourceCode, value.consequent, seen);
    return left !== null && left === resolveGlobalKind(sourceCode, value.alternate, seen) ? left : null;
  }
  if (value.type === "LogicalExpression") {
    if (value.operator === "&&") return resolveGlobalKind(sourceCode, value.right, seen);
    const left = resolveGlobalKind(sourceCode, value.left, seen);
    return left !== null && left === resolveGlobalKind(sourceCode, value.right, seen) ? left : null;
  }
  return null;
}

function resolveLocalGlobalAlias(
  sourceCode: SourceCode,
  identifier: Identifier,
  seen: ReadonlySet<TsVariable>,
): BrowserGlobalKind | null {
  const variable = findVariable(sourceCode.getScope(identifier), identifier.name);
  if (variable === null || seen.has(variable) || variable.defs.length !== 1 || !stableValueBinding(variable)) {
    return null;
  }
  const [definition] = variable.defs;
  if (definition?.type !== "Variable") return null;
  const declarator = definition.node as ESTree.VariableDeclarator;
  if (declarator.init === null) return null;
  const nextSeen = new Set(seen);
  nextSeen.add(variable);
  if (declarator.id.type === "Identifier") {
    return resolveGlobalKind(sourceCode, declarator.init, nextSeen);
  }
  if (declarator.id.type === "ObjectPattern") {
    return resolveDestructuredGlobalAlias(sourceCode, declarator.id, declarator.init, definition.name, nextSeen);
  }
  return null;
}

function resolveDestructuredGlobalAlias(
  sourceCode: SourceCode,
  pattern: ESTree.ObjectPattern,
  init: ESTree.Expression,
  boundName: Identifier,
  seen: ReadonlySet<TsVariable>,
): BrowserGlobalKind | null {
  if (resolveGlobalKind(sourceCode, init, seen) !== "globalObject") return null;
  for (const property of pattern.properties) {
    if (property.type !== "Property") continue;
    const target = property.value;
    if (target === boundName || (target.type === "Identifier" && target.name === boundName.name && parentOf(target) === property)) {
      const prop = bindingPropertyName(property, sourceCode);
      return prop === null ? null : globalKindForName(prop);
    }
  }
  return null;
}

function bindingPropertyName(property: ESTree.BindingProperty, sourceCode: SourceCode): string | null {
  if (property.computed) return scopedStaticString(property.key, sourceCode);
  if (property.key.type === "Identifier") return property.key.name;
  if (property.key.type === "Literal") return String(property.key.value);
  return null;
}

function storedPropertyKey(sourceCode: SourceCode, target: ESTree.MemberExpression): string | null {
  if (!target.computed) return target.property.type === "Identifier" ? target.property.name : null;
  return scopedStaticString(target.property, sourceCode);
}

function cookieName(value: Node, source: Readonly<SourceCode>): string | null {
  const text = cookiePrefix(value, source);
  if (text === null || !text.includes("=")) return null;
  return text.slice(0, text.indexOf("=")).trim();
}

function cookiePrefix(value: Node, source: Readonly<SourceCode>): string | null {
  let expression: Node = behindConstants(value, source);
  while (expression.type === "BinaryExpression" && expression.operator === "+") {
    const leftStatic = scopedStaticString(expression.left, source);
    if (leftStatic !== null && !leftStatic.includes("=")) {
      const rightPart = cookiePrefix(expression.right, source);
      return rightPart !== null ? leftStatic + rightPart : leftStatic;
    }
    expression = behindConstants(expression.left, source);
  }
  if (expression.type === "Literal" && typeof expression.value === "string") return expression.value;
  if (expression.type === "TemplateLiteral") return templateCookiePrefix(expression, source);
  return scopedStaticString(expression, source);
}

function templateCookiePrefix(expression: ESTree.TemplateLiteral, source: Readonly<SourceCode>): string {
  const parts: string[] = [];
  for (let i = 0; i < expression.quasis.length; i += 1) {
    const cooked = expression.quasis[i]?.value.cooked ?? "";
    parts.push(cooked);
    if (cooked.includes("=")) break;
    const expr = expression.expressions[i];
    if (expr === undefined) break;
    const part = scopedStaticString(expr, source);
    if (part === null) break;
    parts.push(part);
    if (part.includes("=")) break;
  }
  return parts.join("");
}

function clearsCookie(value: Node, source: Readonly<SourceCode>): boolean {
  const complete = scopedStaticString(value, source);
  const text = complete ?? cookiePrefix(value, source);
  if (text === null) return false;
  const end = text.indexOf(";");
  const pair = end === -1 ? text : text.slice(0, end);
  const equals = pair.indexOf("=");
  if (equals === -1) return false;
  if ((complete !== null || end !== -1) && trimCookieWhitespace(pair.slice(equals + 1)) === "") return true;
  if (complete === null) return false;
  let deleted = false;
  for (const attribute of text.split(";").slice(1)) {
    const split = attribute.indexOf("=");
    if (split === -1 || trimCookieWhitespace(attribute.slice(0, split)).toLowerCase() !== "max-age") continue;
    const age = trimCookieWhitespace(attribute.slice(split + 1));
    if (!/^-?\d+$/u.test(age)) continue;
    deleted = age.startsWith("-") || /^0+$/u.test(age);
  }
  return deleted;
}

/** RFC6265 WSP is ASCII space or tab, excluding Unicode whitespace. */
function trimCookieWhitespace(value: string): string {
  return value.replaceAll(/^[\t ]+|[\t ]+$/gu, "");
}
