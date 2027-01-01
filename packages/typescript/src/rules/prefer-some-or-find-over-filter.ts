/** @fileoverview prefer-some-or-find-over-filter — a filtered list that is only tested for emptiness or read at its first place. */

import { defineRule, type ESTree, type Identifier, type Node, type SourceCode, tsVariable } from "../types.js";
import { forEachAstChild, isErasedExpression, isFunction, isWrittenOrDeleted, outerExpression, parentOf, unwrapChain, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile } from "../utils/paths.js";
import { localValue, stableValueBinding } from "../utils/stable-value-binding.js";
import { getPropertyName, isUnshadowedGlobal, scopedStaticString, staticValue } from "../utils/static-string.js";

const NAME = "prefer-some-or-find-over-filter";
const MAX_ALIASES = 4;
const EMPTINESS_OPERATORS: ReadonlyMap<unknown, ReadonlySet<string>> = new Map([
  [0, new Set(["===", "==", "!==", "!=", ">", "<="])],
  [1, new Set([">=", "<"])],
]);
/** `unicorn/prefer-array-some` reports these on a direct `list.filter(callback).length`. */
const NATIVE_OPERATORS: ReadonlySet<string> = new Set(["!==", ">"]);
const MUTATORS: ReadonlySet<string> = new Set([
  "add", "assign", "clear", "copyWithin", "defineProperties", "defineProperty",
  "delete", "deleteProperty", "fill", "next", "pop", "push", "reverse", "set",
  "setPrototypeOf", "shift", "sort", "splice", "unshift",
]);
const EFFECTS: ReadonlySet<string> = new Set([
  "AssignmentExpression", "ExpressionStatement", "SequenceExpression", "ThrowStatement", "UpdateExpression", "YieldExpression",
]);

type Use = "some" | "find";

export default defineRule({
  meta: {
    type: "suggestion",
    docs: { description: "Use `some` or `find` when a filtered list only answers whether, or which first, element matches.", url: docsUrl(NAME) },
    schema: [],
    messages: {
      some: "`{{name}}` is built from every match, but the code only asks whether there is one. Write `some` in place of this `filter`, and name the result after the answer. `!` replaces a test for none.",
      find: "`{{name}}` is built from every match, but the code only uses the first one. Write `find` in place of this `filter`, and compare the result with `undefined` to see whether one matched.",
      direct: "This list is built from every match, but the code only asks whether there is one. Write `some` in place of this `filter`. `!` replaces a test for none.",
    },
  },
  createOnce(context) {
    return {
      before: () => context.sourceCode.text.includes("filter") && !isGeneratedFile(context, context.sourceCode.text),
      MemberExpression(node) {
        if (getPropertyName(node) !== "length" || isUncheckedOptionalLength(node) ||
          emptinessUse(node, startsOptional(node), context.sourceCode) === null ||
          filterCallback(node.object, context.sourceCode) === null) return;
        const parent = parentOf(outerChain(node));
        const handledByUnicorn = node.object.type === "CallExpression" && parent?.type === "BinaryExpression" &&
          parent.left === node && NATIVE_OPERATORS.has(parent.operator) &&
          parent.right.type === "Literal" && parent.right.value === 0;
        if (!handledByUnicorn) context.report({ node, messageId: "direct" });
      },
      VariableDeclarator(node) {
        if (node.init === null || node.id.type !== "Identifier" || parentOf(node)?.parent?.type === "ExportNamedDeclaration") return;
        const value = unwrapChain(node.init);
        const isCount = value.type === "MemberExpression" && getPropertyName(value) === "length";
        if (isCount && isUncheckedOptionalLength(value)) return;
        const callback = filterCallback(isCount ? value.object : value, context.sourceCode);
        if (callback === null) return;
        const [variable] = context.sourceCode.getDeclaredVariables(node);
        if (variable === undefined || !stableValueBinding(tsVariable(variable))) return;
        const isOptional = startsOptional(value);
        const uses = new Set(variable.references.filter((reference) => !reference.isWrite())
          .map(({ identifier }) => isCount ? emptinessUse(identifier, isOptional, context.sourceCode) : listUse(identifier, isOptional, context.sourceCode)));
        if (uses.size === 0 || uses.has(null) || uses.size > 1 && !matchesOnlyDefined(callback, context.sourceCode)) return;
        context.report({ node, messageId: uses.has("find") ? "find" : "some", data: { name: node.id.name } });
      },
    };
  },
});

function filterCallback(list: Node, source: SourceCode): Node | null {
  const call = unwrapChain(list);
  if (call.type !== "CallExpression" || call.arguments.length !== 1) return null;
  const callee = unwrapChain(call.callee);
  const [rawCallback] = call.arguments;
  if (callee.type !== "MemberExpression" || getPropertyName(callee) !== "filter" || rawCallback === undefined) return null;
  const callback = unwrapExpression(rawCallback);
  if (callback.type !== "Identifier" && !isFunction(callback) || isDollarReceiver(callee.object, source)) return null;
  const resolved = resolveLocal(source, callback);
  if (isNonCallable(resolved)) return null;
  return isFunction(resolved) && (resolved.async || hasEffect(resolved, source)) ? null : callback;
}

function isNonCallable(node: Node): boolean {
  return node.type === "Literal" || node.type === "TemplateLiteral" || node.type === "ObjectExpression" ||
    node.type === "ArrayExpression" || node.type === "BinaryExpression" || node.type === "UnaryExpression";
}

function isDollarReceiver(node: Node, source: SourceCode, depth = MAX_ALIASES): boolean {
  const current = unwrapChain(node);
  if (current.type === "Identifier") {
    if (/^(?:\$|jQuery$)/u.test(current.name)) return true;
    if (depth <= 0) return false;
    const next = localValue(source, current);
    return next !== null && isDollarReceiver(next, source, depth - 1);
  }
  if (current.type === "MemberExpression") return isDollarReceiver(current.object, source, depth);
  if (current.type === "CallExpression") return isDollarReceiver(current.callee, source, depth);
  if (current.type === "TaggedTemplateExpression") return isDollarReceiver(current.tag, source, depth);
  if (current.type === "LogicalExpression") return isDollarReceiver(current.left, source, depth) || isDollarReceiver(current.right, source, depth);
  return false;
}

function resolveLocal(source: SourceCode, start: Node): Node {
  let current = unwrapExpression(start);
  for (let depth = 0; current.type === "Identifier" && depth < MAX_ALIASES; depth++) {
    const next = localValue(source, current);
    if (next === null) break;
    current = unwrapExpression(next);
  }
  return current;
}

function hasEffect(node: Node, source: SourceCode): boolean {
  if (node.type.startsWith("TS") && !isErasedExpression(node)) return false;
  return EFFECTS.has(node.type) || node.type === "UnaryExpression" && node.operator === "delete" ||
    (node.type === "ForOfStatement" || node.type === "ForInStatement") && node.left.type !== "VariableDeclaration" ||
    node.type === "CallExpression" && MUTATORS.has(getPropertyName(unwrapChain(node.callee)) ?? "") ||
    node.type === "Identifier" && remembersPosition(node, source) ||
    forEachAstChild(node, source.visitorKeys, (child) => hasEffect(child, source));
}

function remembersPosition(identifier: Identifier, source: SourceCode): boolean {
  const parent = parentOf(identifier);
  if (parent?.type === "MemberExpression" && !parent.computed && parent.property === identifier) return false;
  return isStatefulRegex(resolveLocal(source, identifier), source);
}

function isStatefulRegex(value: Node, source: SourceCode, depth = MAX_ALIASES): boolean {
  if (value.type === "Literal") return "regex" in value && /[gy]/u.test(value.regex.flags);
  if (value.type !== "NewExpression" && value.type !== "CallExpression") return false;
  const callee = unwrapExpression(value.callee);
  if (callee.type !== "Identifier" || callee.name !== "RegExp") return false;
  const [pattern, flags] = value.arguments;
  if (flags === undefined) {
    if (depth <= 0 || pattern === undefined) return false;
    return isStatefulRegex(resolveLocal(source, pattern), source, depth - 1);
  }
  const flagValue = staticValue(flags)?.value ?? scopedStaticString(flags, source);
  return typeof flagValue === "string" && /[gy]/u.test(flagValue);
}

function matchesOnlyDefined(callback: Node, source: SourceCode): boolean {
  const resolved = resolveLocal(source, callback);
  if (!isFunction(resolved)) return resolved.type === "Identifier" && resolved.name === "Boolean" && isUnshadowedGlobal(source, resolved);
  const [element] = resolved.params;
  if (element?.type === "ObjectPattern") return true;
  if (element?.type !== "Identifier" || resolved.body === null) return false;
  const variable = source.getDeclaredVariables(resolved).find(({ name }) => name === element.name);
  if (variable === undefined) return false;
  const refs: ReadonlySet<Node> = new Set(variable.references.map(({ identifier }) => identifier));
  return resolved.body.type === "BlockStatement"
    ? blockReadsMember(resolved.body, refs)
    : exprReadsMemberToMatch(resolved.body, refs);
}

function blockReadsMember(block: ESTree.BlockStatement, refs: ReadonlySet<Node>): boolean {
  for (const statement of block.body) {
    switch (statement.type) {
      case "VariableDeclaration":
        if (statement.declarations.some((decl) => decl.init !== null && exprReadsMember(decl.init, refs))) return true;
        break;
      case "ExpressionStatement":
        if (exprReadsMember(statement.expression, refs)) return true;
        break;
      case "ReturnStatement":
        return statement.argument !== null && exprReadsMemberToMatch(statement.argument, refs);
      case "IfStatement":
        return exprReadsMember(statement.test, refs);
      default:
        return false;
    }
  }
  return false;
}

function exprReadsMemberToMatch(node: Node, refs: ReadonlySet<Node>): boolean {
  const expr = unwrapExpression(node);
  return expr.type === "LogicalExpression" && expr.operator === "&&"
    ? exprReadsMemberToMatch(expr.left, refs) || exprReadsMemberToMatch(expr.right, refs)
    : exprReadsMember(expr, refs);
}

function exprReadsMember(node: Node, refs: ReadonlySet<Node>): boolean {
  const expr = unwrapExpression(node);
  switch (expr.type) {
    case "ChainExpression":
      return exprReadsMember(chainPrefix(expr.expression), refs);
    case "MemberExpression":
      return !expr.optional && refs.has(unwrapExpression(expr.object)) ||
        exprReadsMember(expr.object, refs) ||
        !expr.optional && expr.computed && exprReadsMember(expr.property, refs);
    case "BinaryExpression":
      return exprReadsMember(expr.left, refs) || exprReadsMember(expr.right, refs);
    case "UnaryExpression":
      return exprReadsMember(expr.argument, refs);
    case "LogicalExpression":
      return exprReadsMember(expr.left, refs);
    case "ConditionalExpression":
      return exprReadsMember(expr.test, refs);
    case "CallExpression":
      return exprReadsMember(expr.callee, refs) || !expr.optional && expr.arguments.some((arg) => exprReadsMember(arg, refs));
    case "NewExpression":
      return exprReadsMember(expr.callee, refs) || expr.arguments.some((arg) => exprReadsMember(arg, refs));
    case "TemplateLiteral":
      return expr.expressions.some((item) => exprReadsMember(item, refs));
    case "SpreadElement":
      return exprReadsMember(expr.argument, refs);
    case "ArrayExpression":
      return expr.elements.some((item) => item !== null && exprReadsMember(item, refs));
    case "ObjectExpression":
      return expr.properties.some((prop) =>
        prop.type === "SpreadElement"
          ? exprReadsMember(prop.argument, refs)
          : (prop.computed && exprReadsMember(prop.key, refs)) || exprReadsMember(prop.value, refs),
      );
    default:
      return false;
  }
}

function chainPrefix(node: Node): Node {
  let current = unwrapExpression(node);
  let prefix = current;
  while (current.type === "MemberExpression" || current.type === "CallExpression") {
    const next = unwrapExpression(current.type === "MemberExpression" ? current.object : current.callee);
    if (current.optional) prefix = next;
    current = next;
  }
  return prefix;
}

function listUse(identifier: Node, isOptional: boolean, source: SourceCode): Use | null {
  const list = outerExpression(identifier);
  const parent = parentOf(list);
  if (parent?.type === "VariableDeclarator" && parent.id.type === "ArrayPattern") {
    const [first] = parent.id.elements;
    return !isOptional && parent.id.elements.length === 1 && first != null && first.type !== "RestElement" ? "find" : null;
  }
  if (parent?.type !== "MemberExpression" || parent.object !== list || isWrittenOrDeleted(parent) || isOptional && !parent.optional) return null;
  const property = getPropertyName(parent);
  if (property === "length") return emptinessUse(parent, isOptional, source);
  return property === "0" || property === "at" && isCallWithZero(parent) ? "find" : null;
}

function isCallWithZero(callee: ESTree.MemberExpression): boolean {
  const call = parentOf(outerExpression(callee));
  return call?.type === "CallExpression" && unwrapChain(call.callee) === callee &&
    call.arguments.length === 1 && staticValue(call.arguments[0])?.value === 0;
}

function emptinessUse(count: Node, isOptional: boolean, source: SourceCode): Use | null {
  const node = outerChain(count);
  const parent = parentOf(node);
  const isCompared = !isOptional && parent?.type === "BinaryExpression" &&
    EMPTINESS_OPERATORS.get(staticValue(parent.right)?.value)?.has(parent.operator) === true;
  return isCompared || isCondition(node, source) ? "some" : null;
}

function isCondition(value: Node, source: SourceCode): boolean {
  const node = outerChain(value);
  const parent = parentOf(node);
  switch (parent?.type) {
    case "UnaryExpression":
      return parent.operator === "!";
    case "ConditionalExpression":
    case "IfStatement":
      return parent.test === node;
    case "LogicalExpression":
      return isCondition(parent, source);
    case "CallExpression":
      return parent.callee.type === "Identifier" && parent.callee.name === "Boolean" &&
        parent.arguments.length === 1 && parent.arguments[0] === node &&
        isUnshadowedGlobal(source, parent.callee);
    default:
      return false;
  }
}

function isUncheckedOptionalLength(node: ESTree.MemberExpression): boolean {
  return !node.optional && unwrapExpression(node.object).type === "ChainExpression";
}

function startsOptional(node: Node): boolean {
  return parentOf(outerExpression(node))?.type === "ChainExpression";
}

function outerChain(node: Node): Node {
  const outer = outerExpression(node);
  const parent = parentOf(outer);
  return parent?.type === "ChainExpression" ? outerChain(parent) : outer;
}
