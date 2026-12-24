/** @fileoverview _quadratic-includes-fix — build one Set before the statement that repeats an array `includes()`. */

import type { FixFn } from "@oxlint/plugins";

import type { ESTree, Identifier, Node, SourceCode } from "../types.js";
import { forEachAstChild, parentOf, unwrapExpression } from "../utils/ast.js";
import { stableValueBinding } from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName } from "../utils/static-string.js";

const CALLBACK_METHODS: ReadonlySet<string> = new Set([
  "every", "filter", "find", "findIndex", "findLast", "findLastIndex", "flatMap", "map", "some",
]);
const READ_METHODS: ReadonlySet<string> = new Set(["concat", "has", "includes", "join", "slice"]);
const EFFECT_TYPES: ReadonlySet<string> = new Set([
  "AssignmentExpression", "AwaitExpression", "ImportExpression", "NewExpression", "TaggedTemplateExpression",
  "UpdateExpression", "YieldExpression",
]);
const REPEATING_TYPES: ReadonlySet<string> = new Set([
  "DoWhileStatement", "ForInStatement", "ForOfStatement", "ForStatement", "WhileStatement",
]);
const REPEATING_METHODS: ReadonlySet<string> = new Set([
  ...CALLBACK_METHODS, "forEach", "from", "groupBy", "reduce", "reduceRight", "sort", "toSorted",
]);
const STATEMENT_TYPES: ReadonlySet<string> = new Set([
  "ExpressionStatement", "IfStatement", "ReturnStatement", "VariableDeclaration",
]);

export interface QuadraticIncludesFix {
  /** The array's binding: a different type here than at the lookup means the lookup reads a narrowed value. */
  readonly binding: Identifier;
  readonly setName: string;
  readonly fix: FixFn;
}

/**
 * Hoist `new Set(items)` in front of the statement when nothing evaluated between that point and the last
 * callback run can change `items`: every such expression is a read or a known non-mutating array method.
 */
export function quadraticIncludesFix(
  sourceCode: Readonly<SourceCode>,
  lookup: ESTree.CallExpression,
  callback: Node,
): QuadraticIncludesFix | null {
  const [value] = lookup.arguments;
  const member = lookup.callee;
  const iteration = parentOf(callback);
  if (
    lookup.arguments.length !== 1 || value === undefined || value.type === "SpreadElement" ||
    member.type !== "MemberExpression" || member.optional || member.object.type !== "Identifier" ||
    getPropertyName(member) !== "includes" || iteration?.type !== "CallExpression" || !readsOnly(iteration, sourceCode)
  )
    return null;
  const statement = enclosingBlockStatement(iteration);
  if (statement === null || runsRepeatedly(statement) || changesBefore(statement, iteration, sourceCode)) return null;
  const { name } = member.object;
  const variable = findVariable(sourceCode.getScope(member.object), name);
  const definition = variable?.defs[0];
  const binding = definition?.name;
  const setName = `${name}Set`;
  if (
    variable === null || variable.defs.length !== 1 || binding?.type !== "Identifier" ||
    (definition?.type !== "Parameter" && definition?.type !== "Variable") ||
    binding.range[1] > statement.range[0] || !stableValueBinding(variable) ||
    sourceCode.text.includes(setName) || (findVariable(sourceCode.getScope(statement), "Set")?.defs.length ?? 0) > 0 ||
    sourceCode.getCommentsBefore(statement).length > 0 || sourceCode.getCommentsInside(member).length > 0
  )
    return null;
  const lineStart = sourceCode.text.lastIndexOf("\n", statement.range[0] - 1) + 1;
  const indent = sourceCode.text.slice(lineStart, statement.range[0]);
  const separator = indent.trim() === "" ? `${sourceCode.text.includes("\r\n") ? "\r\n" : "\n"}${indent}` : " ";
  return {
    binding,
    setName,
    fix: (fixer) => [
      fixer.insertTextBefore(statement, `const ${setName} = new Set(${name});${separator}`),
      fixer.replaceText(member, `${setName}.has`),
    ],
  };
}

function enclosingBlockStatement(node: Node): Node | null {
  for (let current = node, parent = parentOf(node); parent !== null; current = parent, parent = parentOf(parent)) {
    if (parent.type === "BlockStatement" || parent.type === "Program") {
      return STATEMENT_TYPES.has(current.type) ? current : null;
    }
    if (
      parent.type === "ArrowFunctionExpression" || parent.type === "FunctionExpression" ||
      parent.type === "ClassBody" ||
      (STATEMENT_TYPES.has(current.type) && !(parent.type === "IfStatement" && parent.test !== current))
    )
      return null;
  }
  return null;
}

/** Whether an enclosing loop or array callback would build the Set again on every pass. */
function runsRepeatedly(statement: Node): boolean {
  for (let current = parentOf(statement); current !== null; current = parentOf(current)) {
    if (REPEATING_TYPES.has(current.type)) return true;
    if (current.type === "FunctionDeclaration") return false;
    if (current.type === "ArrowFunctionExpression" || current.type === "FunctionExpression") {
      const call = parentOf(current);
      if (call?.type !== "CallExpression" || call.callee === current) return false;
      const callee = unwrapExpression(call.callee);
      const method = callee.type === "MemberExpression" ? getPropertyName(callee) : null;
      return method !== null && REPEATING_METHODS.has(method);
    }
  }
  return false;
}

function changesBefore(node: Node, iteration: Node, sourceCode: Readonly<SourceCode>): boolean {
  return forEachAstChild(node, sourceCode.visitorKeys, (child) => {
    if (child === iteration || child.range[0] >= iteration.range[1]) return false;
    return child.range[1] >= iteration.range[1]
      ? changesBefore(child, iteration, sourceCode)
      : !readsOnly(child, sourceCode);
  });
}

/** Whether evaluating the expression runs nothing but reads and known non-mutating methods with inline callbacks. */
function readsOnly(node: Node, sourceCode: Readonly<SourceCode>): boolean {
  if (EFFECT_TYPES.has(node.type) || (node.type === "UnaryExpression" && node.operator === "delete")) return false;
  if (node.type === "ArrowFunctionExpression" || node.type === "FunctionExpression") return true;
  if (node.type === "CallExpression") {
    const callee = unwrapExpression(node.callee);
    if (callee.type !== "MemberExpression") return false;
    const method = getPropertyName(callee);
    if (method === null) return false;
    if (CALLBACK_METHODS.has(method)) {
      const [callback] = node.arguments;
      if (
        node.arguments.length !== 1 ||
        (callback?.type !== "ArrowFunctionExpression" && callback?.type !== "FunctionExpression") ||
        callback.async || callback.generator || callback.body === null ||
        ![...callback.params, callback.body].every((part) => readsOnly(part, sourceCode))
      )
        return false;
    } else if (!READ_METHODS.has(method)) return false;
  }
  return !forEachAstChild(node, sourceCode.visitorKeys, (child) => !readsOnly(child, sourceCode));
}
