/**
 * @fileoverview no-error-message-dispatch — branch on structured error types or codes instead of matching substrings in error.message.
 */

import type { Type } from "tsrs/sync";

import { defineRule, type ESTree, type Identifier, type Node, type SourceCode } from "../types.js";
import { outerExpression, parentOf, unwrapExpression } from "../utils/ast.js";
import { nativeTypes, type NativeTypes, unionMembers } from "../utils/checked-native-source.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { findVariable, getPropertyName } from "../utils/static-string.js";
import { type TsrsServices, tsrsServices } from "../utils/tsrs-services.js";

const NAME = "no-error-message-dispatch";
const MAX_SOURCE_LENGTH = 200_000;
const STRING_MATCH_METHODS: ReadonlySet<string> = new Set(["includes", "startsWith", "endsWith", "match"]);
const NORMALIZING_METHODS: ReadonlySet<string> = new Set(["toLowerCase", "toUpperCase", "trim", "trimStart", "trimEnd"]);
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

interface Candidate {
  readonly call: ESTree.CallExpression;
  readonly errorNode: Node;
  readonly syntacticallyProvenError: boolean;
  readonly targetText: string;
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
        "Do not branch on substring or regex matches against `{{target}}`. Error message text is uncontracted and fragile; match an error subclass (`instanceof`), structured error code, or typed result union instead.",
    },
  },
  createOnce(context) {
    let tsrs: TsrsServices | null = null;
    let candidates: Candidate[] = [];

    return {
      before() {
        tsrs = null;
        candidates = [];
        const source = context.sourceCode;
        const file = { filename: context.filename, cwd: context.cwd };
        if (
          source.text.length > MAX_SOURCE_LENGTH ||
          isTestFile(file) ||
          isGeneratedFile(file, source.text) ||
          !source.text.includes(".message")
        ) {
          return false;
        }
        tsrs = tsrsServices(context);
        return true;
      },
      CallExpression(node: ESTree.CallExpression) {
        if (node.optional) return;
        const source = context.sourceCode;
        const matched = extractErrorMessageMatch(node, source);
        if (matched === null || !isInDispatchContext(node)) return;
        const syntacticallyProven = isSyntacticallyProvenError(matched.errorNode, node, source);
        candidates.push({
          call: node,
          errorNode: matched.errorNode,
          syntacticallyProvenError: syntacticallyProven,
          targetText: `${source.getText(matched.errorNode)}.message`,
        });
      },
      "Program:exit"() {
        if (candidates.length === 0) return;
        const needsTypeCheck = candidates.flatMap((item, index) =>
          item.syntacticallyProvenError ? [] : [{ index, node: item.errorNode }],
        );
        const typeProven = new Set<number>();
        if (needsTypeCheck.length > 0 && tsrs !== null) {
          const results = tsrs.run((file) => {
            const native = nativeTypes(file);
            const types = native.file.typesOf(needsTypeCheck.map((entry) => entry.node)) as (Type | undefined)[];
            return types.map((type) => isErrorType(native, type));
          });
          if (results !== null) {
            for (const [i, entry] of needsTypeCheck.entries()) {
              if (results[i] === true) typeProven.add(entry.index);
            }
          }
        }
        for (const [index, candidate] of candidates.entries()) {
          if (!candidate.syntacticallyProvenError && !typeProven.has(index)) continue;
          context.report({
            node: candidate.call,
            messageId: "noErrorMessageDispatch",
            data: { target: candidate.targetText },
          });
        }
      },
    };
  },
});

function extractErrorMessageMatch(
  call: ESTree.CallExpression,
  source: SourceCode,
): { readonly errorNode: Node } | null {
  const callee = unwrapExpression(call.callee);
  if (callee.type !== "MemberExpression" || callee.computed) return null;
  const method = getPropertyName(callee);
  if (method === null) return null;

  // `<err>.message.includes(...)` / `.startsWith(...)` / `.endsWith(...)` / `.match(...)`
  if (STRING_MATCH_METHODS.has(method) && call.arguments.length >= 1) {
    const errorNode = resolveErrorMessageOwner(callee.object, source);
    return errorNode === null ? null : { errorNode };
  }

  // `/pattern/.test(<err>.message)`
  const [arg, extra] = call.arguments;
  if (method === "test" && arg !== undefined && extra === undefined && arg.type !== "SpreadElement") {
    const errorNode = resolveErrorMessageOwner(arg, source);
    if (errorNode !== null && isLikelyRegExpReceiver(callee.object, source)) return { errorNode };
  }

  return null;
}

function resolveErrorMessageOwner(node: Node, source: SourceCode): Node | null {
  const expr = stripNormalizingCalls(node);
  if (expr.type === "MemberExpression" && !expr.computed && getPropertyName(expr) === "message") {
    return unwrapExpression(expr.object);
  }
  if (expr.type === "Identifier") {
    const init = singleImmutableVarInit(expr, source);
    return init === null ? null : extractErrorOwnerFromAliasInit(init, source);
  }
  return null;
}

function stripNormalizingCalls(node: Node): Node {
  let expr = unwrapExpression(node);
  if (expr.type === "ChainExpression") expr = unwrapExpression(expr.expression);
  while (expr.type === "CallExpression" && expr.arguments.length === 0) {
    const callee = unwrapExpression(expr.callee);
    if (callee.type !== "MemberExpression" || callee.computed) break;
    const method = getPropertyName(callee);
    if (method === null || !NORMALIZING_METHODS.has(method)) break;
    expr = unwrapExpression(callee.object);
  }
  return expr;
}

function singleImmutableVarInit(id: Identifier, source: SourceCode): Node | null {
  const variable = findVariable(source.getScope(id), id.name);
  const [def, extra] = variable?.defs ?? [];
  if (variable === null || def === undefined || extra !== undefined || def.type !== "Variable") return null;
  const decl = def.node as ESTree.VariableDeclarator;
  if (decl.id.type !== "Identifier" || decl.init === null || variable.references.some((ref) => ref.isWrite() && ref.init !== true)) {
    return null;
  }
  return decl.init;
}

function extractErrorOwnerFromAliasInit(init: Node, source: SourceCode): Node | null {
  const expr = unwrapExpression(init);
  if (expr.type === "ConditionalExpression") {
    return resolveErrorMessageOwner(expr.consequent, source) ?? resolveErrorMessageOwner(expr.alternate, source);
  }
  return resolveErrorMessageOwner(expr, source);
}

function isLikelyRegExpReceiver(receiver: Node, source: SourceCode): boolean {
  const expr = unwrapExpression(receiver);
  if (
    (expr.type === "Literal" && "regex" in expr && expr.regex !== undefined) ||
    (expr.type === "NewExpression" && expr.callee.type === "Identifier" && expr.callee.name === "RegExp")
  ) {
    return true;
  }
  if (expr.type === "Identifier") {
    const init = singleImmutableVarInit(expr, source);
    if (init !== null) return isLikelyRegExpReceiver(init, source);
  }
  return false;
}

function isInDispatchContext(call: ESTree.CallExpression): boolean {
  let current: Node = outerExpression(call);
  let parent = parentOf(current);
  while (parent !== null) {
    if (isBranchingParent(parent, current)) return true;
    if (parent.type === "VariableDeclarator" && parent.init === current && parent.id.type === "Identifier") {
      return isBooleanPredicateVariableName(parent.id.name);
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

function isBooleanPredicateVariableName(name: string): boolean {
  return /^(?:is|has|should|can|was|did|match|matches)[A-Z0-9_]/u.test(name);
}

function isSyntacticallyProvenError(errorNode: Node, call: ESTree.CallExpression, source: SourceCode): boolean {
  if (errorNode.type !== "Identifier") return false;
  const variable = findVariable(source.getScope(errorNode), errorNode.name);
  if (variable !== null && variable.defs.some((def) => def.type === "CatchClause")) return true;
  let current: Node | null = parentOf(call);
  while (current !== null) {
    if (
      (current.type === "LogicalExpression" && containsInstanceofErrorCheck(current.left, errorNode.name)) ||
      ((current.type === "IfStatement" || current.type === "ConditionalExpression") &&
        containsInstanceofErrorCheck(current.test, errorNode.name))
    ) {
      return true;
    }
    current = parentOf(current);
  }
  return false;
}

function containsInstanceofErrorCheck(node: Node, name: string): boolean {
  const expr = unwrapExpression(node);
  if (expr.type === "BinaryExpression" && expr.operator === "instanceof") {
    const left = unwrapExpression(expr.left);
    const right = unwrapExpression(expr.right);
    return left.type === "Identifier" && left.name === name && right.type === "Identifier" && /Error|Exception$/u.test(right.name);
  }
  if (expr.type === "UnaryExpression" && expr.operator === "!") {
    return containsInstanceofErrorCheck(expr.argument, name);
  }
  if (expr.type === "LogicalExpression") {
    return containsInstanceofErrorCheck(expr.left, name) || containsInstanceofErrorCheck(expr.right, name);
  }
  return false;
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
  const symbol = type.getSymbol();
  if (symbol !== undefined && BUILTIN_ERROR_NAMES.has(symbol.name)) return true;
  if (type.isClassOrInterface()) {
    const bases = type.getBaseTypes() ?? [];
    return bases.some((base) => isSingleErrorType(native, base, seen));
  }
  return false;
}
