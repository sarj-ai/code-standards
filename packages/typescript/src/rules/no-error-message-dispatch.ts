/**
 * @fileoverview no-error-message-dispatch — branch on structured error types or codes instead of matching substrings in error.message.
 */

import type { Type } from "tsrs/sync";

import {
  defineRule,
  type ESTree,
  type Identifier,
  type Node,
  type SourceCode,
  type TsReference,
  type TsVariable,
} from "../types.js";
import { isFunction, outerExpression, parentOf, unwrapExpression } from "../utils/ast.js";
import { nativeTypes, type NativeTypes, unionMembers } from "../utils/checked-native-source.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { findVariable, getPropertyName, isUnshadowedGlobal, staticString } from "../utils/static-string.js";
import { tsrsServices } from "../utils/tsrs-services.js";

const NAME = "no-error-message-dispatch";
const MAX_SOURCE_LENGTH = 200_000;
const DESTRUCTURE_MESSAGE_RE = /\b(?:const|let|var)\s*\{[^}\n]*\bmessage\b[^}\n]*\}\s*(?::[^=\n]+)?=/u;
const STRINGIFIED_ERROR_HINT_RE = /\bcatch\b|(?:Error|Exception)\b/u;
const DISPATCH_HINT_RE = /\.(?:includes|startsWith|endsWith|match|indexOf|lastIndexOf|search|test|exec|has|get)\s*\(|[!=]=|\bswitch\s*\(/u;
const ERROR_CLASS_NAME_RE = /(?:Error|Exception)$/u;
const BOOLEAN_PREDICATE_NAME_RE = /^(?:is|has|should|can|was|did|match|matches)[A-Z0-9_]/u;
const STRING_MATCH_METHODS: ReadonlySet<string> = new Set([
  "includes",
  "startsWith",
  "endsWith",
  "match",
  "indexOf",
  "lastIndexOf",
  "search",
]);
const CANDIDATE_CALL_METHODS: ReadonlySet<string> = new Set([
  "includes",
  "startsWith",
  "endsWith",
  "match",
  "indexOf",
  "lastIndexOf",
  "search",
  "test",
  "exec",
  "has",
  "get",
]);
const NORMALIZING_METHODS: ReadonlySet<string> = new Set(["toLowerCase", "toUpperCase", "trim", "trimStart", "trimEnd"]);
const EQUALITY_OPERATORS: ReadonlySet<string> = new Set(["===", "!==", "==", "!="]);
const MUTATING_COLLECTION_METHODS: ReadonlySet<string> = new Set([
  "add",
  "set",
  "delete",
  "clear",
  "push",
  "pop",
  "shift",
  "unshift",
  "splice",
]);
const BUILTIN_ERROR_NAMES: ReadonlySet<string> = new Set([
  "Error",
  "TypeError",
  "RangeError",
  "ReferenceError",
  "SyntaxError",
  "URIError",
  "EvalError",
  "AggregateError",
  "DOMException",
]);

type OwnerMode = "message" | "stringified";

interface Candidate {
  readonly reportNode: Node;
  readonly errorNode: Node;
  readonly syntacticallyProvenError: boolean;
  readonly targetText: string;
}

interface ImmutableVarDecl {
  readonly variable: TsVariable;
  readonly declarator: ESTree.VariableDeclarator;
  readonly init: Node;
}

export default defineRule({
  meta: {
    type: "problem",
    docs: {
      description: "Branch on structured error types or codes instead of matching substrings in error.message.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      noErrorMessageDispatch:
        "Do not branch on string or regex matches against `{{target}}`. Error message text is uncontracted and fragile; match an error subclass (`instanceof`), structured error code, or typed result union instead.",
    },
  },
  createOnce(context) {
    let candidates: Candidate[] = [];
    let messageAliasNames = new Set<string>();

    function recordCandidate(reportNode: Node, errorNode: Node, source: SourceCode): void {
      const syntacticallyProvenError = isSyntacticallyProvenError(errorNode, reportNode, source);
      // `String(value)` is common on ordinary values, so it is never worth a type lookup.
      if (!syntacticallyProvenError && parentOf(outerExpression(errorNode))?.type === "CallExpression") return;
      candidates.push({
        reportNode,
        errorNode,
        syntacticallyProvenError,
        targetText: `${source.getText(errorNode)}.message`,
      });
    }

    return {
      before() {
        candidates = [];
        messageAliasNames = new Set();
        const file = { filename: context.filename, cwd: context.cwd };
        if (isTestFile(file)) return false;
        const text = context.sourceCode.text;
        if (
          text.length > MAX_SOURCE_LENGTH ||
          (!text.includes(".message") &&
            !(text.includes("String(") && STRINGIFIED_ERROR_HINT_RE.test(text)) &&
            !(text.includes("message") && DESTRUCTURE_MESSAGE_RE.test(text))) ||
          !DISPATCH_HINT_RE.test(text) ||
          isGeneratedFile(file, text)
        ) {
          return false;
        }
        return true;
      },
      VariableDeclarator(node: ESTree.VariableDeclarator) {
        if (node.init === null) return;
        if (node.id.type === "Identifier") {
          if (initMentionsMessageOrAlias(node.init, messageAliasNames)) {
            messageAliasNames.add(node.id.name);
          }
          return;
        }
        if (node.id.type === "ObjectPattern") {
          const bound = destructuredMessageBindingName(node.id);
          if (bound !== null) messageAliasNames.add(bound);
        }
      },
      CallExpression(node: ESTree.CallExpression) {
        if (node.optional || node.arguments.length === 0) return;
        const callee = node.callee.type === "MemberExpression" ? node.callee : unwrapExpression(node.callee);
        if (callee.type !== "MemberExpression" || callee.computed || callee.property.type !== "Identifier") return;
        const method = callee.property.name;
        if (!CANDIDATE_CALL_METHODS.has(method)) return;
        const source = context.sourceCode;
        const errorNode = extractCallErrorOwner(node, callee.object, method, source, messageAliasNames);
        if (errorNode === null) return;
        recordCandidate(node, errorNode, source);
      },
      BinaryExpression(node: ESTree.BinaryExpression) {
        if (!EQUALITY_OPERATORS.has(node.operator)) return;
        const source = context.sourceCode;
        const errorNode = extractEqualityErrorOwner(node, source, messageAliasNames);
        if (errorNode === null || !isInDispatchContext(node)) return;
        recordCandidate(node, errorNode, source);
      },
      SwitchStatement(node: ESTree.SwitchStatement) {
        if (!node.cases.some((branch) => branch.test !== null && isNonEmptyStaticString(branch.test))) return;
        const source = context.sourceCode;
        const errorNode = resolveErrorTextOwner(node.discriminant, source, messageAliasNames);
        if (errorNode === null) return;
        recordCandidate(node, errorNode, source);
      },
      "Program:exit"() {
        if (candidates.length === 0) return;
        const typeProven = resolveTypeProvenCandidates(candidates, context);
        for (const [index, candidate] of candidates.entries()) {
          if (!candidate.syntacticallyProvenError && !typeProven.has(index)) continue;
          context.report({
            node: candidate.reportNode,
            messageId: "noErrorMessageDispatch",
            data: { target: candidate.targetText },
          });
        }
      },
    };
  },
});

function initMentionsMessageOrAlias(node: Node, aliases: ReadonlySet<string>): boolean {
  switch (node.type) {
    case "MemberExpression":
      return !node.computed && node.property.type === "Identifier" && node.property.name === "message";
    case "Identifier":
      return aliases.has(node.name);
    case "ConditionalExpression":
      return initMentionsMessageOrAlias(node.consequent, aliases) || initMentionsMessageOrAlias(node.alternate, aliases);
    case "LogicalExpression":
      return (
        (node.operator === "??" || node.operator === "||") &&
        (initMentionsMessageOrAlias(node.left, aliases) || initMentionsMessageOrAlias(node.right, aliases))
      );
    case "CallExpression":
    case "ChainExpression":
    case "TSAsExpression":
    case "TSSatisfiesExpression":
    case "TSNonNullExpression":
    case "TSTypeAssertion": {
      const expr = stripNormalizingCalls(node);
      if (expr.type === "CallExpression") return expr.callee.type === "Identifier" && expr.callee.name === "String";
      return expr !== node && initMentionsMessageOrAlias(expr, aliases);
    }
    default:
      return false;
  }
}

function extractCallErrorOwner(
  call: ESTree.CallExpression,
  receiver: Node,
  method: string,
  source: SourceCode,
  aliases: ReadonlySet<string>,
): Node | null {
  if (STRING_MATCH_METHODS.has(method)) {
    const errorNode = resolveErrorTextOwner(receiver, source, aliases);
    if (errorNode !== null && (method === "match" || isInDispatchContext(call))) return errorNode;
  }

  return extractArgumentErrorOwner(call, receiver, method, source, aliases);
}

function extractArgumentErrorOwner(
  call: ESTree.CallExpression,
  receiver: Node,
  method: string,
  source: SourceCode,
  aliases: ReadonlySet<string>,
): Node | null {
  if (method !== "test" && method !== "exec" && method !== "includes" && method !== "has" && method !== "get") {
    return null;
  }
  const [arg, extra] = call.arguments;
  if (arg === undefined || extra !== undefined || arg.type === "SpreadElement") return null;

  const errorNode = resolveErrorTextOwner(arg, source, aliases);
  if (errorNode === null) return null;

  if (method === "test" || method === "exec") {
    if (method === "test" && !isInDispatchContext(call)) return null;
    return isLikelyRegExpReceiver(receiver, source, new Set()) ? errorNode : null;
  }

  if (method !== "get" && !isInDispatchContext(call)) return null;
  return isStaticStringCollection(receiver, method, source, new Set()) ? errorNode : null;
}

function isLikelyRegExpReceiver(receiver: Node, source: SourceCode, seen: Set<TsVariable>): boolean {
  const expr = unwrapExpression(receiver);
  if (
    (expr.type === "Literal" && "regex" in expr && expr.regex !== undefined) ||
    (expr.type === "NewExpression" && expr.callee.type === "Identifier" && expr.callee.name === "RegExp")
  ) {
    return true;
  }
  if (expr.type === "Identifier") {
    const resolved = singleImmutableVarDecl(expr, source);
    if (resolved !== null && resolved.declarator.id.type === "Identifier" && !seen.has(resolved.variable)) {
      seen.add(resolved.variable);
      return isLikelyRegExpReceiver(resolved.init, source, seen);
    }
  }
  return false;
}

function isStaticStringCollection(
  receiver: Node,
  method: "includes" | "has" | "get",
  source: SourceCode,
  seen: Set<TsVariable>,
): boolean {
  const expr = unwrapExpression(receiver);
  if (expr.type === "Identifier") {
    const resolved = singleImmutableVarDecl(expr, source);
    if (
      resolved === null ||
      resolved.declarator.id.type !== "Identifier" ||
      seen.has(resolved.variable) ||
      hasMutatingCollectionCall(resolved.variable)
    ) {
      return false;
    }
    seen.add(resolved.variable);
    return isStaticStringCollection(resolved.init, method, source, seen);
  }
  if (method === "includes") return isStaticStringArrayExpr(expr);
  if (expr.type !== "NewExpression" || expr.callee.type !== "Identifier" || expr.arguments.length !== 1) return false;
  const [firstArg] = expr.arguments;
  if (firstArg === undefined || firstArg.type === "SpreadElement") return false;
  if (method === "has" && expr.callee.name === "Set") return isStaticStringArrayNode(firstArg, source, seen);
  if (method === "get" && expr.callee.name === "Map") return isStaticStringMapEntriesNode(firstArg, source, seen);
  return false;
}

function hasMutatingCollectionCall(variable: TsVariable): boolean {
  return variable.references.some((ref) => isMutatingCollectionRef(ref));
}

function isMutatingCollectionRef(ref: TsReference): boolean {
  const parent = parentOf(ref.identifier);
  if (parent?.type !== "MemberExpression" || parent.object !== ref.identifier || parent.computed) return false;
  const method = getPropertyName(parent);
  if (method === null || !MUTATING_COLLECTION_METHODS.has(method)) return false;
  const grandParent = parentOf(parent);
  return grandParent?.type === "CallExpression" && grandParent.callee === parent;
}

function isStaticStringArrayNode(node: Node, source: SourceCode, seen: Set<TsVariable>): boolean {
  const expr = unwrapExpression(node);
  if (expr.type === "Identifier") {
    const resolved = singleImmutableVarDecl(expr, source);
    if (
      resolved === null ||
      resolved.declarator.id.type !== "Identifier" ||
      seen.has(resolved.variable) ||
      hasMutatingCollectionCall(resolved.variable)
    ) {
      return false;
    }
    seen.add(resolved.variable);
    return isStaticStringArrayNode(resolved.init, source, seen);
  }
  return isStaticStringArrayExpr(expr);
}

function isStaticStringArrayExpr(node: Node): boolean {
  if (node.type !== "ArrayExpression" || node.elements.length === 0) return false;
  return node.elements.every(
    (element) => element !== null && element.type !== "SpreadElement" && isNonEmptyStaticString(element),
  );
}

function isStaticStringMapEntriesNode(node: Node, source: SourceCode, seen: Set<TsVariable>): boolean {
  const expr = unwrapExpression(node);
  if (expr.type === "Identifier") {
    const resolved = singleImmutableVarDecl(expr, source);
    if (
      resolved === null ||
      resolved.declarator.id.type !== "Identifier" ||
      seen.has(resolved.variable) ||
      hasMutatingCollectionCall(resolved.variable)
    ) {
      return false;
    }
    seen.add(resolved.variable);
    return isStaticStringMapEntriesNode(resolved.init, source, seen);
  }
  if (expr.type !== "ArrayExpression" || expr.elements.length === 0) return false;
  return expr.elements.every((entry) => {
    if (entry === null || entry.type === "SpreadElement") return false;
    const tuple = unwrapExpression(entry);
    if (tuple.type !== "ArrayExpression" || tuple.elements.length !== 2) return false;
    const [key] = tuple.elements;
    return key != null && key.type !== "SpreadElement" && isNonEmptyStaticString(key);
  });
}

function extractEqualityErrorOwner(
  node: ESTree.BinaryExpression,
  source: SourceCode,
  aliases: ReadonlySet<string>,
): Node | null {
  if (isNonEmptyStaticString(node.right)) {
    return resolveErrorTextOwner(node.left, source, aliases);
  }
  if (isNonEmptyStaticString(node.left)) {
    return resolveErrorTextOwner(node.right, source, aliases);
  }
  return null;
}

// `String(error)` holds the message too, but an `.message` read anywhere in the expression is reported first.
function resolveErrorTextOwner(node: Node, source: SourceCode, aliases: ReadonlySet<string>): Node | null {
  return (
    resolveErrorMessageOwner(node, source, aliases, new Set(), "message") ??
    resolveErrorMessageOwner(node, source, aliases, new Set(), "stringified")
  );
}

function resolveErrorMessageOwner(
  node: Node,
  source: SourceCode,
  aliases: ReadonlySet<string>,
  seen: Set<TsVariable>,
  mode: OwnerMode,
): Node | null {
  const expr = stripNormalizingCalls(node);
  if (expr.type === "MemberExpression" && !expr.computed && getPropertyName(expr) === "message") {
    return unwrapExpression(expr.object);
  }
  if (expr.type === "ConditionalExpression") {
    return (
      resolveErrorMessageOwner(expr.consequent, source, aliases, seen, mode) ??
      resolveErrorMessageOwner(expr.alternate, source, aliases, seen, mode)
    );
  }
  if (expr.type === "LogicalExpression" && (expr.operator === "??" || expr.operator === "||")) {
    return (
      resolveErrorMessageOwner(expr.left, source, aliases, seen, mode) ??
      resolveErrorMessageOwner(expr.right, source, aliases, seen, mode)
    );
  }
  if (expr.type === "Identifier" && aliases.has(expr.name)) {
    return resolveAliasedErrorOwner(expr, source, aliases, seen, mode);
  }
  const stringified = mode === "stringified" ? stringCallArgument(expr, source) : null;
  return stringified === null ? null : (resolveErrorMessageOwner(stringified, source, aliases, seen, mode) ?? stringified);
}

function stringCallArgument(node: Node, source: SourceCode): Node | null {
  if (
    node.type !== "CallExpression" ||
    node.callee.type !== "Identifier" ||
    node.callee.name !== "String" ||
    !isUnshadowedGlobal(source, node.callee)
  ) {
    return null;
  }
  const [argument, extra] = node.arguments;
  if (argument === undefined || extra !== undefined || argument.type === "SpreadElement") return null;
  return unwrapExpression(argument);
}

function resolveAliasedErrorOwner(
  id: Identifier,
  source: SourceCode,
  aliases: ReadonlySet<string>,
  seen: Set<TsVariable>,
  mode: OwnerMode,
): Node | null {
  const resolved = singleImmutableVarDecl(id, source);
  if (resolved === null || seen.has(resolved.variable)) return null;
  seen.add(resolved.variable);
  if (resolved.declarator.id.type === "ObjectPattern") {
    return destructuredMessageBindingName(resolved.declarator.id) === id.name
      ? unwrapExpression(resolved.init)
      : null;
  }
  if (resolved.declarator.id.type === "Identifier") {
    return resolveErrorMessageOwner(resolved.init, source, aliases, seen, mode);
  }
  return null;
}

function destructuredMessageBindingName(pattern: ESTree.ObjectPattern): string | null {
  for (const prop of pattern.properties) {
    if (prop.type !== "Property" || getPropertyName(prop) !== "message") continue;
    const target = prop.value.type === "AssignmentPattern" ? prop.value.left : prop.value;
    if (target.type === "Identifier") return target.name;
  }
  return null;
}

function stripNormalizingCalls(node: Node): Node {
  let expr = unwrapExpression(node);
  while (true) {
    if (expr.type === "ChainExpression") {
      expr = unwrapExpression(expr.expression);
      continue;
    }
    if (expr.type !== "CallExpression" || expr.arguments.length !== 0) break;
    const callee = unwrapExpression(expr.callee);
    if (callee.type !== "MemberExpression" || callee.computed) break;
    const method = getPropertyName(callee);
    if (method === null || !NORMALIZING_METHODS.has(method)) break;
    expr = unwrapExpression(callee.object);
  }
  return expr;
}

function singleImmutableVarDecl(id: Identifier, source: SourceCode): ImmutableVarDecl | null {
  const variable = findVariable(source.getScope(id), id.name);
  const [def, extra] = variable?.defs ?? [];
  if (variable === null || def === undefined || extra !== undefined || def.type !== "Variable") return null;
  const declarator = def.node as ESTree.VariableDeclarator;
  if (
    declarator.init === null ||
    variable.references.some((ref) => ref.isWrite() && ref.init !== true)
  ) {
    return null;
  }
  return { variable, declarator, init: declarator.init };
}

function isNonEmptyStaticString(node: Node): boolean {
  const value = staticString(node);
  return value !== null && value.trim().length > 0;
}

function isInDispatchContext(expr: Node): boolean {
  let current: Node = outerExpression(expr);
  let parent = parentOf(current);
  while (parent !== null) {
    if (isBranchingParent(parent, current)) return true;
    if (parent.type === "VariableDeclarator" && parent.init === current && parent.id.type === "Identifier") {
      return BOOLEAN_PREDICATE_NAME_RE.test(parent.id.name);
    }
    if (!isPassthroughExpression(parent)) return false;
    current = parent;
    parent = parentOf(current);
  }
  return false;
}

function isBranchingParent(parent: Node, child: Node): boolean {
  switch (parent.type) {
    case "IfStatement":
    case "ConditionalExpression":
    case "WhileStatement":
    case "DoWhileStatement":
      return parent.test === child;
    case "SwitchStatement":
      return parent.discriminant === child;
    case "ReturnStatement":
      return parent.argument === child;
    case "ArrowFunctionExpression":
      return parent.body === child;
    default:
      return false;
  }
}

function isPassthroughExpression(node: Node): boolean {
  return (
    node.type === "UnaryExpression" ||
    node.type === "LogicalExpression" ||
    node.type === "BinaryExpression" ||
    node.type === "ChainExpression"
  );
}

function isSyntacticallyProvenError(errorNode: Node, dispatchNode: Node, source: SourceCode): boolean {
  if (errorNode.type !== "Identifier") return false;
  const variable = findVariable(source.getScope(errorNode), errorNode.name);
  if (
    (variable !== null && (isCatchVariable(variable) || hasBuiltinErrorAnnotation(variable, source))) ||
    hasPositiveInstanceofErrorGuard(errorNode, errorNode.name, variable, source)
  ) {
    return true;
  }
  if (
    dispatchNode !== errorNode &&
    variable !== null &&
    findVariable(source.getScope(dispatchNode), errorNode.name) === variable
  ) {
    return hasPositiveInstanceofErrorGuard(dispatchNode, errorNode.name, variable, source);
  }
  return false;
}

function isCatchVariable(variable: TsVariable): boolean {
  return variable.defs.some((def) => def.type === "CatchClause");
}

function hasBuiltinErrorAnnotation(variable: TsVariable, source: SourceCode): boolean {
  const [def, extra] = variable.defs;
  if (def === undefined || extra !== undefined) return false;
  const nameNode = def.name as (Identifier & { typeAnnotation?: ESTree.TSTypeAnnotation | null }) | null | undefined;
  const annotation = nameNode?.typeAnnotation;
  if (annotation == null) return false;
  return isBuiltinErrorTypeNode(annotation.typeAnnotation, shadowedBuiltinErrors(source));
}

function shadowedBuiltinErrors(source: SourceCode): ReadonlySet<string> {
  const shadowed = new Set<string>();
  for (const statement of source.ast.body) {
    collectShadowedErrorNames(statement, shadowed);
  }
  return shadowed;
}

function collectShadowedErrorNames(statement: Node, shadowed: Set<string>): void {
  switch (statement.type) {
    case "TSTypeAliasDeclaration":
    case "TSInterfaceDeclaration":
    case "ClassDeclaration":
      if (statement.id !== null && BUILTIN_ERROR_NAMES.has(statement.id.name)) {
        shadowed.add(statement.id.name);
      }
      return;
    case "ExportNamedDeclaration":
      if (statement.declaration !== null) collectShadowedErrorNames(statement.declaration, shadowed);
      return;
    case "ExportDefaultDeclaration":
      collectShadowedErrorNames(statement.declaration, shadowed);
      return;
    case "ImportDeclaration":
      for (const specifier of statement.specifiers) {
        if (BUILTIN_ERROR_NAMES.has(specifier.local.name)) shadowed.add(specifier.local.name);
      }
      return;
    default:
      return;
  }
}

function isBuiltinErrorTypeNode(node: ESTree.TSType, shadowed: ReadonlySet<string>): boolean {
  switch (node.type) {
    case "TSParenthesizedType":
      return isBuiltinErrorTypeNode(node.typeAnnotation, shadowed);
    case "TSTypeReference":
      return (
        node.typeName.type === "Identifier" &&
        BUILTIN_ERROR_NAMES.has(node.typeName.name) &&
        !shadowed.has(node.typeName.name)
      );
    case "TSUnionType":
      return (
        node.types.some((member) => isBuiltinErrorTypeNode(member, shadowed)) &&
        node.types.every(
          (member) =>
            isBuiltinErrorTypeNode(member, shadowed) ||
            member.type === "TSNullKeyword" ||
            member.type === "TSUndefinedKeyword",
        )
      );
    case "TSIntersectionType":
      return node.types.some((member) => isBuiltinErrorTypeNode(member, shadowed));
    default:
      return false;
  }
}

function hasPositiveInstanceofErrorGuard(
  startNode: Node,
  name: string,
  variable: TsVariable | null,
  source: SourceCode,
): boolean {
  let child: Node = startNode;
  let parent = parentOf(child);
  while (parent !== null) {
    if (isFunction(parent)) return false;
    if (guardsChildAsError(parent, child, name, variable, source)) return true;
    child = parent;
    parent = parentOf(child);
  }
  return false;
}

function guardsChildAsError(
  parent: Node,
  child: Node,
  name: string,
  variable: TsVariable | null,
  source: SourceCode,
): boolean {
  switch (parent.type) {
    case "LogicalExpression":
      return parent.right === child && logicalParentGuardsError(parent, name, variable, source);
    case "IfStatement":
    case "ConditionalExpression":
      if (parent.consequent === child) return isPositiveInstanceofError(parent.test, name, variable, source);
      if (parent.alternate === child) return isNegatedInstanceofError(parent.test, name, variable, source);
      return false;
    case "BlockStatement":
      return hasPrecedingEarlyReturnGuard(parent.body, child, name, variable, source);
    default:
      return false;
  }
}

function logicalParentGuardsError(
  parent: ESTree.LogicalExpression,
  name: string,
  variable: TsVariable | null,
  source: SourceCode,
): boolean {
  switch (parent.operator) {
    case "&&":
      return isPositiveInstanceofError(parent.left, name, variable, source);
    case "||":
      return isNegatedInstanceofError(parent.left, name, variable, source);
    case "??":
      return false;
  }
}

function hasPrecedingEarlyReturnGuard(
  statements: readonly ESTree.Statement[],
  child: Node,
  name: string,
  variable: TsVariable | null,
  source: SourceCode,
): boolean {
  for (const statement of statements) {
    if (statement === child) return false;
    if (
      statement.type === "IfStatement" &&
      statement.alternate === null &&
      alwaysExits(statement.consequent) &&
      isNegatedInstanceofError(statement.test, name, variable, source)
    ) {
      return true;
    }
  }
  return false;
}

function alwaysExits(statement: Node): boolean {
  switch (statement.type) {
    case "ReturnStatement":
    case "ThrowStatement":
    case "ContinueStatement":
    case "BreakStatement":
      return true;
    case "BlockStatement":
      return statement.body.some((entry) => alwaysExits(entry));
    default:
      return false;
  }
}

function isPositiveInstanceofError(
  node: Node,
  name: string,
  variable: TsVariable | null,
  source: SourceCode,
): boolean {
  const expr = unwrapExpression(node);
  if (isDirectInstanceofError(expr, name, variable, source)) return true;
  if (expr.type === "UnaryExpression" && expr.operator === "!") {
    return isNegatedInstanceofError(expr.argument, name, variable, source);
  }
  if (expr.type === "LogicalExpression") {
    if (expr.operator === "&&") {
      return (
        isPositiveInstanceofError(expr.left, name, variable, source) ||
        isPositiveInstanceofError(expr.right, name, variable, source)
      );
    }
    if (expr.operator === "||") {
      return (
        isPositiveInstanceofError(expr.left, name, variable, source) &&
        isPositiveInstanceofError(expr.right, name, variable, source)
      );
    }
  }
  return false;
}

function isNegatedInstanceofError(
  node: Node,
  name: string,
  variable: TsVariable | null,
  source: SourceCode,
): boolean {
  const expr = unwrapExpression(node);
  if (expr.type === "UnaryExpression" && expr.operator === "!") {
    return isPositiveInstanceofError(expr.argument, name, variable, source);
  }
  if (expr.type === "LogicalExpression") {
    if (expr.operator === "||") {
      return (
        isNegatedInstanceofError(expr.left, name, variable, source) ||
        isNegatedInstanceofError(expr.right, name, variable, source)
      );
    }
    if (expr.operator === "&&") {
      return (
        isNegatedInstanceofError(expr.left, name, variable, source) &&
        isNegatedInstanceofError(expr.right, name, variable, source)
      );
    }
  }
  return false;
}

function isDirectInstanceofError(
  node: Node,
  name: string,
  variable: TsVariable | null,
  source: SourceCode,
): boolean {
  if (node.type !== "BinaryExpression" || node.operator !== "instanceof") return false;
  const left = unwrapExpression(node.left);
  if (
    left.type !== "Identifier" ||
    left.name !== name ||
    (variable !== null && findVariable(source.getScope(left), left.name) !== variable)
  ) {
    return false;
  }
  return isErrorClassExpression(node.right);
}

function isErrorClassExpression(node: Node): boolean {
  const right = unwrapExpression(node);
  if (right.type === "Identifier") return ERROR_CLASS_NAME_RE.test(right.name);
  if (right.type === "MemberExpression" && !right.computed) {
    const prop = getPropertyName(right);
    return prop !== null && ERROR_CLASS_NAME_RE.test(prop);
  }
  return false;
}

function resolveTypeProvenCandidates(
  candidates: readonly Candidate[],
  context: Parameters<Parameters<typeof defineRule>[0]["createOnce"]>[0],
): ReadonlySet<number> {
  const needsTypeCheck = candidates.flatMap((item, index) =>
    item.syntacticallyProvenError ? [] : [{ index, node: item.errorNode }],
  );
  const typeProven = new Set<number>();
  if (needsTypeCheck.length === 0) return typeProven;
  const tsrs = tsrsServices(context);
  if (tsrs === null) return typeProven;

  const uniqueNodes: Node[] = [];
  const nodeToSlot = new Map<Node, number>();
  for (const entry of needsTypeCheck) {
    if (!nodeToSlot.has(entry.node)) {
      nodeToSlot.set(entry.node, uniqueNodes.length);
      uniqueNodes.push(entry.node);
    }
  }

  const results = tsrs.run((file) => {
    const native = nativeTypes(file);
    const types = native.file.typesOf(uniqueNodes) as (Type | undefined)[];
    return types.map((type) => isErrorType(native, type));
  });
  if (results === null) return typeProven;

  for (const entry of needsTypeCheck) {
    const slot = nodeToSlot.get(entry.node);
    if (slot !== undefined && results[slot] === true) typeProven.add(entry.index);
  }
  return typeProven;
}

function isErrorType(native: NativeTypes, type: Type | undefined): boolean {
  if (type === undefined) return false;
  const flags = native.sync.TypeFlags;
  const nonNullable = type.getNonNullableType();
  if ((nonNullable.flags & (flags.Any | flags.Unknown | flags.Never)) !== 0) return false;
  return unionMembers(nonNullable).some((member) => isSingleErrorType(native, member, new Set()));
}

function isSingleErrorType(native: NativeTypes, type: Type, seen: Set<number>): boolean {
  if (seen.has(type.id)) return false;
  seen.add(type.id);
  if (type.isIntersectionType()) {
    return type.getTypes().some((member) => isSingleErrorType(native, member, seen));
  }
  if ((type.flags & native.sync.TypeFlags.TypeParameter) !== 0) {
    const constraint = native.checker.getBaseConstraintOfType(type);
    return (
      constraint !== undefined &&
      unionMembers(constraint.getNonNullableType()).some((member) => isSingleErrorType(native, member, seen))
    );
  }
  const symbol = type.getSymbol();
  if (symbol !== undefined && BUILTIN_ERROR_NAMES.has(symbol.name)) return true;
  if (type.isClassOrInterface()) {
    const bases = type.getBaseTypes() ?? [];
    return bases.some((base) => isSingleErrorType(native, base, seen));
  }
  return false;
}
