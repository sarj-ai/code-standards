/** @fileoverview no-message-origin-string-matching — bind incoming origin checks to actual browser message events. */
import { defineRule, type ESTree, type Node, type SourceCode, type TsVariable } from "../types.js";
import { isFunction, isWrittenOrDeleted, outerExpression, parentOf, unwrapChain, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile } from "../utils/paths.js";
import { localValue, stableValueBinding } from "../utils/stable-value-binding.js";
import { findVariable, isUnshadowedGlobal, scopedStaticString, staticPropertyName, staticValue } from "../utils/static-string.js";

const NAME = "no-message-origin-string-matching";
const GLOBALS: ReadonlySet<string> = new Set(["window", "self", "globalThis"]);
const UNCONDITIONAL_MATCHERS: ReadonlySet<string> = new Set([
  "startsWith",
  "endsWith",
  "includes",
  "indexOf",
  "lastIndexOf",
]);
const PATTERN_MATCHERS: ReadonlySet<string> = new Set(["search", "match"]);
const REGEX_TEST_METHODS: ReadonlySet<string> = new Set(["test", "exec"]);
const ORIGIN_NORMALIZERS: ReadonlySet<string> = new Set([
  "toLowerCase",
  "toUpperCase",
  "toLocaleLowerCase",
  "toLocaleUpperCase",
  "trim",
  "trimStart",
  "trimEnd",
]);
const MAX_RESOLVE_DEPTH = 8;

type ListenerFunction = ESTree.Function | ESTree.ArrowFunctionExpression;

interface RegexInfo {
  readonly pattern: string;
  readonly unicodeSets: boolean;
}

export default defineRule({
  meta: {
    type: "problem",
    docs: {
      description: "Compare incoming browser message origins against exact trusted origins.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      originMatch:
        "A prefix, suffix or substring match does not establish a trusted message origin. Compare exact allowlisted origins, or parse the origin and validate the intended scheme, host and port.",
    },
  },
  createOnce(context) {
    let listeners: Set<ListenerFunction>;
    return {
      before(): boolean | void {
        listeners = new Set();
        const text = context.sourceCode.text;
        if (
          (!text.includes("addEventListener") && !text.includes("onmessage")) ||
          isGeneratedFile({ filename: context.filename, cwd: context.cwd }, text)
        )
          return false;
      },
      CallExpression(node: ESTree.CallExpression): void {
        const listener = addEventListenerCallback(node, context.sourceCode);
        if (listener !== null) listeners.add(listener);
      },
      AssignmentExpression(node: ESTree.AssignmentExpression): void {
        const listener = onMessageCallback(node, context.sourceCode);
        if (listener !== null) listeners.add(listener);
      },
      "Program:exit"(): void {
        if (listeners.size === 0) return;
        const source = context.sourceCode;
        const eventBindings = new Set<TsVariable>();
        const originBindings = new Set<TsVariable>();
        for (const listener of listeners) {
          collectListenerBindings(listener, source, eventBindings, originBindings);
        }
        const reported = [...findOriginMatchCalls(source, eventBindings, originBindings)].sort(
          (left, right) => left.range[0] - right.range[0],
        );
        for (const node of reported) {
          context.report({ node, messageId: "originMatch" });
        }
      },
    };
  },
});

function addEventListenerCallback(
  call: ESTree.CallExpression,
  source: SourceCode,
): ListenerFunction | null {
  const callee = unwrapChain(call.callee);
  const ambientCall =
    callee.type === "Identifier" &&
    callee.name === "addEventListener" &&
    isUnshadowedGlobal(source, callee);
  const globalCall =
    callee.type === "MemberExpression" &&
    staticPropertyName(callee, source) === "addEventListener" &&
    isAmbientGlobal(callee.object, source);
  const [type, listener] = call.arguments;
  if (
    (!ambientCall && !globalCall) ||
    type === undefined ||
    scopedStaticString(type, source) !== "message" ||
    listener === undefined
  )
    return null;
  return resolveListenerFunction(listener, source, true, 0, new Set());
}

function onMessageCallback(
  assignment: ESTree.AssignmentExpression,
  source: SourceCode,
): ListenerFunction | null {
  if (assignment.operator !== "=") return null;
  const left = unwrapExpression(assignment.left);
  const ambientGlobalProp =
    left.type === "Identifier" &&
    left.name === "onmessage" &&
    isUnshadowedGlobal(source, left);
  const globalMember =
    left.type === "MemberExpression" &&
    staticPropertyName(left, source) === "onmessage" &&
    isAmbientGlobal(left.object, source);
  if (!ambientGlobalProp && !globalMember) return null;
  return resolveListenerFunction(assignment.right, source, false, 0, new Set());
}

function isAmbientGlobal(node: Node, source: SourceCode): boolean {
  const current = unwrapChain(node);
  if (current.type === "Identifier") {
    return GLOBALS.has(current.name) && isUnshadowedGlobal(source, current);
  }
  if (current.type === "MemberExpression") {
    const property = staticPropertyName(current, source);
    return property !== null && GLOBALS.has(property) && isAmbientGlobal(current.object, source);
  }
  return false;
}

function resolveListenerFunction(
  expression: Node,
  source: SourceCode,
  allowListenerObject: boolean,
  depth: number,
  visited: Set<TsVariable>,
): ListenerFunction | null {
  if (depth > MAX_RESOLVE_DEPTH) return null;
  const node = unwrapChain(expression);
  if (isFunction(node)) return node.body === null ? null : node;
  if (node.type === "Identifier") {
    const variable = findVariable(source.getScope(node), node.name);
    if (variable === null || visited.has(variable)) return null;
    visited.add(variable);
    const resolved = localValue(source, node);
    return resolved === null
      ? null
      : resolveListenerFunction(resolved, source, allowListenerObject, depth + 1, visited);
  }
  if (allowListenerObject && node.type === "ObjectExpression") {
    const handler = findLastInitPropertyValue(node, "handleEvent", source);
    return handler === null
      ? null
      : resolveListenerFunction(handler, source, false, depth + 1, visited);
  }
  const target = boundTarget(node, source);
  if (target !== null) {
    return resolveListenerFunction(target, source, false, depth + 1, visited);
  }
  return null;
}

function boundTarget(node: Node, source: SourceCode): Node | null {
  if (node.type !== "CallExpression" || node.arguments.length > 1 || node.arguments[0]?.type === "SpreadElement") {
    return null;
  }
  const callee = unwrapChain(node.callee);
  return callee.type === "MemberExpression" && staticPropertyName(callee, source) === "bind" ? callee.object : null;
}

function findLastInitPropertyValue(
  object: ESTree.ObjectExpression,
  name: string,
  source: SourceCode,
): Node | null {
  for (let index = object.properties.length - 1; index >= 0; index--) {
    const property = object.properties[index];
    if (property?.type === "Property" && property.kind === "init" && propertyKeyMatches(property, name, source)) {
      return property.value;
    }
  }
  return null;
}

function propertyKeyMatches(
  property: { readonly computed: boolean; readonly key: Node },
  name: string,
  source: SourceCode,
): boolean {
  if (property.computed) {
    if (scopedStaticString(property.key, source) === name) return true;
    const evaluated = staticValue(property.key);
    return evaluated !== null && String(evaluated.value) === name;
  }
  if (property.key.type === "Identifier") return property.key.name === name;
  return property.key.type === "Literal" && String(property.key.value) === name;
}

function collectListenerBindings(
  listener: ListenerFunction,
  source: SourceCode,
  eventBindings: Set<TsVariable>,
  originBindings: Set<TsVariable>,
): void {
  if (listener.body === null) return;
  const [first, second] = listener.params;
  const rawParam = first?.type === "Identifier" && first.name === "this" ? second : first;
  if (rawParam === undefined) return;
  const param = rawParam.type === "AssignmentPattern" ? rawParam.left : rawParam;
  const bodyScope = source.getScope(listener.body);
  if (param.type === "Identifier") {
    const binding = findVariable(bodyScope, param.name);
    if (binding !== null && binding.defs.length === 1 && stableValueBinding(binding)) {
      eventBindings.add(binding);
    }
    return;
  }
  if (param.type === "ObjectPattern") {
    const originIdentifier = destructuredOriginIdentifier(param, source);
    if (originIdentifier === null) return;
    const binding = findVariable(bodyScope, originIdentifier.name);
    if (binding !== null && binding.defs.length === 1 && stableValueBinding(binding)) {
      originBindings.add(binding);
    }
  }
}

function destructuredOriginIdentifier(
  pattern: ESTree.ObjectPattern,
  source: SourceCode,
): ESTree.BindingIdentifier | null {
  for (const property of pattern.properties) {
    if (property.type !== "Property" || !propertyKeyMatches(property, "origin", source)) continue;
    const target = property.value.type === "AssignmentPattern" ? property.value.left : property.value;
    if (target.type === "Identifier") return target;
  }
  return null;
}

function findOriginMatchCalls(
  source: SourceCode,
  eventBindings: Set<TsVariable>,
  originBindings: Set<TsVariable>,
): Set<ESTree.CallExpression> {
  const reported = new Set<ESTree.CallExpression>();
  const eventQueue = [...eventBindings];
  const originQueue = [...originBindings];

  for (let index = 0; index < eventQueue.length; index++) {
    const eventVariable = eventQueue[index];
    if (eventVariable === undefined) continue;
    for (const reference of eventVariable.references) {
      if (reference.isWrite()) continue;
      traceEventReference(
        reference.identifier,
        source,
        eventBindings,
        eventQueue,
        originBindings,
        originQueue,
        reported,
      );
    }
  }

  for (let index = 0; index < originQueue.length; index++) {
    const originVariable = originQueue[index];
    if (originVariable === undefined) continue;
    for (const reference of originVariable.references) {
      if (reference.isWrite()) continue;
      traceOriginExpression(reference.identifier, source, originBindings, originQueue, reported, 0);
    }
  }

  return reported;
}

function traceEventReference(
  identifier: Node,
  source: SourceCode,
  eventBindings: Set<TsVariable>,
  eventQueue: TsVariable[],
  originBindings: Set<TsVariable>,
  originQueue: TsVariable[],
  reported: Set<ESTree.CallExpression>,
): void {
  const current = outerChainOrErased(identifier);
  const parent = parentOf(current);
  if (parent === null) return;
  if (parent.type === "VariableDeclarator" && parent.init === current) {
    if (parent.id.type === "Identifier") {
      addStableBinding(parent.id, source, eventBindings, eventQueue);
      return;
    }
    if (parent.id.type === "ObjectPattern") {
      const originIdentifier = destructuredOriginIdentifier(parent.id, source);
      if (originIdentifier !== null) {
        addStableBinding(originIdentifier, source, originBindings, originQueue);
      }
    }
    return;
  }
  if (
    parent.type === "MemberExpression" &&
    parent.object === current &&
    staticPropertyName(parent, source) === "origin" &&
    !isWrittenOrDeleted(parent)
  ) {
    traceOriginExpression(parent, source, originBindings, originQueue, reported, 0);
  }
}

function traceOriginExpression(
  expression: Node,
  source: SourceCode,
  originBindings: Set<TsVariable>,
  originQueue: TsVariable[],
  reported: Set<ESTree.CallExpression>,
  depth: number,
): void {
  if (depth > MAX_RESOLVE_DEPTH) return;
  const current = outerChainOrErased(expression);
  const parent = parentOf(current);
  if (parent === null) return;

  if (parent.type === "VariableDeclarator" && parent.init === current && parent.id.type === "Identifier") {
    addStableBinding(parent.id, source, originBindings, originQueue);
    return;
  }

  if (isEmptyStringFallback(parent, current, source)) {
    traceOriginExpression(parent, source, originBindings, originQueue, reported, depth + 1);
    return;
  }

  if (parent.type === "MemberExpression" && parent.object === current) {
    checkOriginMemberCall(parent, source, originBindings, originQueue, reported, depth);
    return;
  }

  if (parent.type === "CallExpression" && parent.arguments[0] === current) {
    checkRegexMethodCall(parent, source, reported);
  }
}

function isEmptyStringFallback(parent: Node, current: Node, source: SourceCode): boolean {
  return (
    parent.type === "LogicalExpression" &&
    (parent.operator === "??" || parent.operator === "||") &&
    parent.left === current &&
    scopedStaticString(parent.right, source) === ""
  );
}

function checkOriginMemberCall(
  member: ESTree.MemberExpression,
  source: SourceCode,
  originBindings: Set<TsVariable>,
  originQueue: TsVariable[],
  reported: Set<ESTree.CallExpression>,
  depth: number,
): void {
  const call = enclosingCalleeCall(member);
  const method = call === null ? null : staticPropertyName(member, source);
  if (call === null || method === null) return;
  if (ORIGIN_NORMALIZERS.has(method) && call.arguments.length === 0) {
    traceOriginExpression(call, source, originBindings, originQueue, reported, depth + 1);
    return;
  }
  if (UNCONDITIONAL_MATCHERS.has(method)) {
    reported.add(call);
    return;
  }
  const [firstArg] = call.arguments;
  if (
    PATTERN_MATCHERS.has(method) &&
    firstArg !== undefined &&
    firstArg.type !== "SpreadElement" &&
    isUnanchoredPattern(firstArg, source, true)
  ) {
    reported.add(call);
  }
}

function checkRegexMethodCall(
  call: ESTree.CallExpression,
  source: SourceCode,
  reported: Set<ESTree.CallExpression>,
): void {
  const callee = unwrapChain(call.callee);
  if (callee.type !== "MemberExpression") return;
  const method = staticPropertyName(callee, source);
  if (method !== null && REGEX_TEST_METHODS.has(method) && isUnanchoredPattern(callee.object, source, false)) {
    reported.add(call);
  }
}

function addStableBinding(
  identifier: ESTree.BindingIdentifier,
  source: SourceCode,
  set: Set<TsVariable>,
  queue: TsVariable[],
): void {
  const variable = findVariable(source.getScope(identifier), identifier.name);
  if (variable === null || set.has(variable) || variable.defs.length !== 1 || !stableValueBinding(variable)) return;
  set.add(variable);
  queue.push(variable);
}

function enclosingCalleeCall(member: ESTree.MemberExpression): ESTree.CallExpression | null {
  const callee = outerChainOrErased(member);
  const parent = parentOf(callee);
  return parent?.type === "CallExpression" && parent.callee === callee ? parent : null;
}

function outerChainOrErased(node: Node): Node {
  let current = outerExpression(node);
  let parent = parentOf(current);
  while (parent?.type === "ChainExpression" && parent.expression === current) {
    current = outerExpression(parent);
    parent = parentOf(current);
  }
  return current;
}

function isUnanchoredPattern(node: Node, source: SourceCode, allowPlainString: boolean): boolean {
  const info = staticRegexInfo(node, source, allowPlainString, 0, new Set());
  return (
    info !== null &&
    !isAnchoredPattern(info.pattern, { unicodeSets: info.unicodeSets, needStart: true, needEnd: true }, 0)
  );
}

function staticRegexInfo(
  node: Node,
  source: SourceCode,
  allowPlainString: boolean,
  depth: number,
  visited: Set<TsVariable>,
): RegexInfo | null {
  if (depth > MAX_RESOLVE_DEPTH) return null;
  const resolved = unwrapChain(node);
  if (resolved.type === "Identifier") {
    const variable = findVariable(source.getScope(resolved), resolved.name);
    if (variable === null || visited.has(variable)) return null;
    visited.add(variable);
    const value = localValue(source, resolved);
    return value === null ? null : staticRegexInfo(value, source, allowPlainString, depth + 1, visited);
  }
  if (resolved.type === "Literal") return literalRegexInfo(resolved, allowPlainString);
  if (allowPlainString) {
    const stringValue = scopedStaticString(resolved, source);
    if (stringValue !== null) return { pattern: stringValue, unicodeSets: false };
  }
  return resolved.type === "NewExpression" || resolved.type === "CallExpression"
    ? regExpConstructorInfo(resolved, source, depth, visited)
    : null;
}

function literalRegexInfo(literal: Extract<Node, { type: "Literal" }>, allowPlainString: boolean): RegexInfo | null {
  if ("regex" in literal && literal.regex !== undefined) {
    return { pattern: literal.regex.pattern, unicodeSets: literal.regex.flags.includes("v") };
  }
  return allowPlainString && typeof literal.value === "string"
    ? { pattern: literal.value, unicodeSets: false }
    : null;
}

function regExpConstructorInfo(
  call: ESTree.NewExpression | ESTree.CallExpression,
  source: SourceCode,
  depth: number,
  visited: Set<TsVariable>,
): RegexInfo | null {
  if (!isAmbientRegExp(call.callee, source)) return null;
  const [patternArg, flagsArg] = call.arguments;
  if (patternArg === undefined || patternArg.type === "SpreadElement") return null;
  const inner = staticRegexInfo(patternArg, source, true, depth + 1, visited);
  if (inner === null) return null;
  if (flagsArg === undefined || flagsArg.type === "SpreadElement") return inner;
  const flags = scopedStaticString(flagsArg, source);
  return { pattern: inner.pattern, unicodeSets: flags !== null && flags.includes("v") };
}

function isAmbientRegExp(callee: Node, source: SourceCode): boolean {
  const current = unwrapChain(callee);
  if (current.type === "Identifier") {
    return current.name === "RegExp" && isUnshadowedGlobal(source, current);
  }
  return (
    current.type === "MemberExpression" &&
    staticPropertyName(current, source) === "RegExp" &&
    isAmbientGlobal(current.object, source)
  );
}

interface AnchorRequirements {
  readonly unicodeSets: boolean;
  readonly needStart: boolean;
  readonly needEnd: boolean;
}

function isAnchoredPattern(pattern: string, requirements: AnchorRequirements, depth: number): boolean {
  if (!requirements.needStart && !requirements.needEnd) return true;
  if (depth > MAX_RESOLVE_DEPTH) return false;
  const alternatives = splitTopLevelAlternatives(pattern, requirements.unicodeSets);
  if (alternatives.length > 1) {
    return alternatives.every((alt) => isAnchoredPattern(alt, requirements, depth + 1));
  }
  let body = alternatives[0] ?? "";
  let missingStart = requirements.needStart;
  let missingEnd = requirements.needEnd;
  if (missingStart && body.startsWith("^")) {
    body = body.slice(1);
    missingStart = false;
  }
  if (missingEnd && endsWithUnescapedDollar(body)) {
    body = body.slice(0, -1);
    missingEnd = false;
  }
  if (!missingStart && !missingEnd) return true;
  const unwrapped = unwrapSingleGroup(body, requirements.unicodeSets);
  return (
    unwrapped !== null &&
    isAnchoredPattern(
      unwrapped,
      { unicodeSets: requirements.unicodeSets, needStart: missingStart, needEnd: missingEnd },
      depth + 1,
    )
  );
}

function unwrapSingleGroup(pattern: string, unicodeSets: boolean): string | null {
  if (!pattern.startsWith("(") || !pattern.endsWith(")") || matchingGroupClose(pattern, unicodeSets) !== pattern.length - 1) {
    return null;
  }
  const body = pattern.slice(1, -1);
  if (!body.startsWith("?")) return body;
  if (body.startsWith("?:")) return body.slice(2);
  if (body.startsWith("?<") && !body.startsWith("?<=") && !body.startsWith("?<!")) {
    const closeName = body.indexOf(">", 2);
    return closeName > 2 ? body.slice(closeName + 1) : null;
  }
  const modifierMatch = /^\?[ims-]+:/.exec(body);
  return modifierMatch === null ? null : body.slice(modifierMatch[0].length);
}

function matchingGroupClose(pattern: string, unicodeSets: boolean): number {
  let depth = 0;
  let charClassDepth = 0;
  let escaped = false;
  for (let index = 0; index < pattern.length; index++) {
    const ch = pattern[index];
    if (escaped) {
      escaped = false;
      continue;
    }
    if (ch === "\\") {
      escaped = true;
    } else if (ch === "[" && (charClassDepth === 0 || unicodeSets)) {
      charClassDepth++;
    } else if (ch === "]" && charClassDepth > 0) {
      charClassDepth--;
    } else if (charClassDepth === 0) {
      if (ch === "(") depth++;
      else if (ch === ")") {
        depth--;
        if (depth === 0) return index;
      }
    }
  }
  return -1;
}

function splitTopLevelAlternatives(pattern: string, unicodeSets: boolean): string[] {
  const alternatives: string[] = [];
  let start = 0;
  let depth = 0;
  let charClassDepth = 0;
  let escaped = false;
  for (let index = 0; index < pattern.length; index++) {
    const ch = pattern[index];
    if (escaped) {
      escaped = false;
      continue;
    }
    if (ch === "\\") {
      escaped = true;
    } else if (ch === "[" && (charClassDepth === 0 || unicodeSets)) {
      charClassDepth++;
    } else if (ch === "]" && charClassDepth > 0) {
      charClassDepth--;
    } else if (charClassDepth === 0) {
      if (ch === "(") depth++;
      else if (ch === ")" && depth > 0) depth--;
      else if (ch === "|" && depth === 0) {
        alternatives.push(pattern.slice(start, index));
        start = index + 1;
      }
    }
  }
  alternatives.push(pattern.slice(start));
  return alternatives;
}

function endsWithUnescapedDollar(text: string): boolean {
  if (!text.endsWith("$")) return false;
  let backslashes = 0;
  for (let index = text.length - 2; index >= 0 && text[index] === "\\"; index--) {
    backslashes++;
  }
  return backslashes % 2 === 0;
}
