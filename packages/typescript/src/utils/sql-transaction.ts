/** @fileoverview sql-transaction — whether a value is a database transaction, by its name, its type or how it was made. */

import type { ESTree, Node, SourceCode, TsVariable } from "../types.js";
import { forEachAstChild, parentOf, unwrapExpression } from "./ast.js";
import { findVariable, getPropertyName, staticString } from "./static-string.js";

const TRANSACTION_NAME = /^(?:transaction|trx|tx)$/u;
const TRANSACTION_TYPE = /\b(?:ClientBase|PoolClient|Queryable\w*|TransactionClient|\w*Transaction)\b(?!\[)/u;
const OPENS_TRANSACTION = /transaction$|^begin$|^withTx$/iu;

/** Whether `node` holds a transaction that was already open when `user` began. */
export function isTransaction(node: Node, user: Node, source: SourceCode, seen = new Set<TsVariable>()): boolean {
  const value = unwrapExpression(node);
  if (value.type === "MemberExpression") {
    const { object, property } = value;
    if (property.type !== "Identifier" && property.type !== "PrivateIdentifier") return false;
    return TRANSACTION_NAME.test(property.name) || isTransaction(object, user, source, seen) || TRANSACTION_TYPE.test(fieldTypeOf(value, source));
  }
  const variable = variableOf(value, source);
  const definition = variable?.defs[0];
  if (variable === null || definition === undefined || seen.has(variable) || definition.name.range[0] >= user.range[0] && definition.name.range[1] <= user.range[1]) return false;
  seen.add(variable);
  if (TRANSACTION_NAME.test(variable.name) || TRANSACTION_TYPE.test(typeOfVariable(definition.name, source)) ||
    variable.references.some(({ identifier }) => identifier.range[0] < user.range[0] && beginsTransaction(identifier)) ||
    definition.node.type === "VariableDeclarator" && definition.node.init?.type === "NewExpression" &&
      definition.node.init.arguments.some((argument) => isTransaction(argument, user, source, seen))) return true;
  const callback = definition.type === "Parameter" ? parentOf(definition.node) : null;
  return callback?.type === "CallExpression" && opensTransaction(callback);
}

/** `db.transaction(callback)`, `sql.begin(callback)` and `db.transaction().execute(callback)`. */
export function opensTransaction(call: ESTree.CallExpression): boolean {
  if (OPENS_TRANSACTION.test(calleeName(call) ?? "")) return true;
  return call.callee.type === "MemberExpression" && call.callee.object.type === "CallExpression" && opensTransaction(call.callee.object);
}

/** `client.query("BEGIN")` and `runner.startTransaction()` */
function beginsTransaction(receiver: Node): boolean {
  const member = parentOf(receiver);
  const call = member?.type === "MemberExpression" && member.object === receiver ? parentOf(member) : null;
  return call?.type === "CallExpression" && call.callee === member &&
    (calleeName(call) === "startTransaction" || /^\s*(?:begin|start transaction)\b/iu.test(staticString(call.arguments[0]) ?? ""));
}

/** Whether `this.save()` calls a method of this class that uses a field with the transaction. */
export function methodUsesTransaction(name: Node, source: SourceCode): boolean {
  const method = classBodyOf(name)?.body.find((member) => member.type === "MethodDefinition" && source.getText(member.key) === source.getText(name));
  const uses = (node: Node): boolean => TRANSACTION_TYPE.test(fieldTypeOf(node, source)) || forEachAstChild(node, source.visitorKeys, uses);
  return method !== undefined && uses(method);
}

export function classBodyOf(node: Node): ESTree.ClassBody | null {
  let owner: Node | null = node;
  while (owner !== null && owner.type !== "ClassBody") owner = parentOf(owner);
  return owner;
}

/** The written type of `this.field`, declared in the class body or as a constructor parameter. */
export function fieldTypeOf(node: Node, source: SourceCode): string {
  if (node.type !== "MemberExpression" || node.object.type !== "ThisExpression") return "";
  const field = node.property;
  if (field.type !== "Identifier" && field.type !== "PrivateIdentifier") return "";
  for (const member of classBodyOf(field)?.body ?? []) {
    if (member.type === "PropertyDefinition" && "name" in member.key && member.key.name === field.name) {
      return typeTextOf(member, source);
    }
    if (member.type !== "MethodDefinition") continue;
    for (const parameter of member.value.params) {
      if (parameter.type === "TSParameterProperty" && parameter.parameter.type === "Identifier" && parameter.parameter.name === field.name) {
        return typeTextOf(parameter.parameter, source);
      }
    }
  }
  return "";
}

/** The written type of a variable, also of `client` in `({ client }: { client: PoolClient })`. */
export function typeOfVariable(name: Node, source: SourceCode): string {
  const property = parentOf(name);
  const pattern = property?.type === "Property" ? parentOf(property) : null;
  if (property?.type !== "Property" || pattern?.type !== "ObjectPattern") return typeTextOf(name, source);
  const type = pattern.typeAnnotation?.typeAnnotation;
  const member = type?.type === "TSTypeLiteral"
    ? type.members.find((candidate) => candidate.type === "TSPropertySignature" && source.getText(candidate.key) === source.getText(property.key)) : undefined;
  return member === undefined ? "" : typeTextOf(member, source);
}

function typeTextOf(node: Node, source: SourceCode): string {
  return "typeAnnotation" in node && node.typeAnnotation != null ? source.getText(node.typeAnnotation) : "";
}

export function calleeName(call: ESTree.CallExpression): string | null {
  const callee = unwrapExpression(call.callee);
  if (callee.type === "Identifier") return callee.name;
  return callee.type === "MemberExpression" ? getPropertyName(callee) : null;
}

export function variableOf(node: Node, source: SourceCode): TsVariable | null {
  const value = unwrapExpression(node);
  return value.type === "Identifier" ? findVariable(source.getScope(value), value.name) : null;
}
