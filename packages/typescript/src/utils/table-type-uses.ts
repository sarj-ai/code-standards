/**
 * @fileoverview table-type-uses — whether a stricter type on a module table could reach code that relies on the looser one.
 */

import type { ESTree, Node, SourceCode, TsVariable } from "../types.js";
import { outerExpression, parentOf } from "./ast.js";
import { isConstDeclaration } from "./stable-value-binding.js";
import { findVariable, getPropertyName, staticPropertyName } from "./static-string.js";

const READER_CALLS: ReadonlySet<string> = new Set(["JSON.stringify", "Object.entries", "Object.hasOwn", "Object.keys", "Object.values"]);
const HOOK_NAME_RE = /^use[A-Z]/u;

interface TableUseOptions {
  /** Whether a copy made with `{ ...table }` drops the stricter type. */
  readonly spreadIsSafe: boolean;
  readonly acceptsRead: (member: ESTree.MemberExpression) => boolean;
}

/** Whether every use reads the table on the spot, so that no inferred type elsewhere becomes stricter with it. */
export function tableTypeStaysLocal(root: TsVariable, source: SourceCode, options: TableUseOptions): boolean {
  const pending = [root];
  const seen = new Set<TsVariable>();
  for (let variable = pending.pop(); variable !== undefined; variable = pending.pop()) {
    if (seen.has(variable)) continue;
    seen.add(variable);
    for (const reference of variable.references) {
      if (reference.init === true) continue;
      const use = tableUse(outerExpression(reference.identifier), source, options);
      if (use === "escapes") return false;
      if (use !== "local") pending.push(use);
    }
  }
  return true;
}

function tableUse(value: Node, source: SourceCode, options: TableUseOptions): "local" | "escapes" | TsVariable {
  const parent = parentOf(value);
  switch (parent?.type) {
    case "MemberExpression": return parent.object === value && options.acceptsRead(parent) ? "local" : "escapes";
    case "TSTypeQuery": {
      const operator = parentOf(parent);
      return operator?.type === "TSTypeOperator" && operator.operator === "keyof" ? "local" : "escapes";
    }
    case "ConditionalExpression":
    case "LogicalExpression":
      return tableUse(outerExpression(parent), source, options);
    case "BinaryExpression":
    case "ForInStatement":
      return "local";
    case "SpreadElement": return options.spreadIsSafe && parentOf(parent)?.type === "ObjectExpression" ? "local" : "escapes";
    case "JSXExpressionContainer": return parentOf(parent)?.type === "JSXAttribute" ? "local" : "escapes";
    case "CallExpression": return callKeepsNoType(parent, value, source) ? "local" : "escapes";
    case "VariableDeclarator": return declaredAlias(parent, source);
    default: return "escapes";
  }
}

function callKeepsNoType(call: ESTree.CallExpression, value: Node, source: SourceCode): boolean {
  if (call.callee === value) return false;
  // A callback beside the table can receive it with an inferred type.
  if (call.arguments.some((argument) => argument.type === "ArrowFunctionExpression" || argument.type === "FunctionExpression")) return false;
  if (parentOf(call)?.type === "ExpressionStatement") return true;
  const { callee } = call;
  if (callee.type === "MemberExpression") {
    return callee.object.type === "Identifier" &&
      READER_CALLS.has(`${callee.object.name}.${staticPropertyName(callee, source) ?? ""}`) &&
      (findVariable(source.getScope(callee.object), callee.object.name)?.defs.length ?? 0) === 0;
  }
  if (callee.type !== "Identifier") return false;
  const [definition, extra] = findVariable(source.getScope(callee), callee.name)?.defs ?? [];
  if (definition === undefined || extra !== undefined || (definition.type as string) === "Parameter" || (definition.node.type === "VariableDeclarator" && definition.node.id.typeAnnotation != null)) return false;
  const declared = definition.node.type === "VariableDeclarator" ? definition.node.init : definition.node;
  return (declared?.type === "FunctionDeclaration" || declared?.type === "ArrowFunctionExpression" || declared?.type === "FunctionExpression") &&
    declared.typeParameters == null;
}

function declaredAlias(declarator: ESTree.VariableDeclarator, source: SourceCode): "local" | "escapes" | TsVariable {
  if (declarator.id.typeAnnotation != null) return "local";
  if (!isConstDeclaration(parentOf(declarator))) return "escapes";
  if (declarator.id.type === "ObjectPattern") {
    return declarator.id.properties.some((property) => property.type === "RestElement") ? "escapes" : "local";
  }
  return (source.getDeclaredVariables(declarator)[0] as TsVariable | undefined) ?? "escapes";
}

/** Whether a looked-up value that loses `undefined` cannot make the inferred type of something writable stricter. */
export function lookupTypeStaysLocal(member: ESTree.MemberExpression): boolean {
  let nested = false;
  for (let value = outerExpression(member); ;) {
    const parent = parentOf(value);
    switch (parent?.type) {
      case "LogicalExpression":
        if (parent.operator === "??" && parent.left === value) return true;
        break;
      case "ConditionalExpression":
        if (parent.test === value) return true;
        break;
      case "ChainExpression":
        break;
      case "ArrayExpression":
      case "ObjectExpression":
      case "Property":
        nested = true;
        break;
      case "AssignmentPattern":
        return false;
      case "CallExpression":
        return !HOOK_NAME_RE.test(parent.callee.type === "Identifier" ? parent.callee.name : getPropertyName(parent.callee) ?? "");
      case "VariableDeclarator":
        return parent.id.typeAnnotation != null || (!nested && isConstDeclaration(parentOf(parent)));
      default:
        return true;
    }
    value = outerExpression(parent);
  }
}
