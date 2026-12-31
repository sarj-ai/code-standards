/**
 * @fileoverview _awaited-query — follow a value back to the `await` it comes from, and a call to the SQL it reaches.
 */

import type { ESTree, Node, SourceCode } from "../types.js";
import { forEachOwnAstChild, parentOf, unwrapExpression } from "../utils/ast.js";
import { sqlTextOf } from "../utils/sql.js";
import { findVariable } from "../utils/static-string.js";

const PROMISE_ALL = /^await\s+Promise\.all\b/u;
/** A call that returns the row it is given; any other call may compute something new. */
const PARSER = /parse$/iu;

export function plain(node: Node): Node {
  const value = unwrapExpression(node);
  return value.type === "ChainExpression" ? plain(value.expression) : value;
}

/** Follow `rows[0]`, `parse(await read())`, destructuring and variables back to each awaited expression. */
export function awaitedCalls(source: SourceCode, input: Node, seen = new Set<Node>()): Node[] {
  const node = plain(input);
  if (seen.has(node)) return [];
  seen.add(node);
  switch (node.type) {
    case "AwaitExpression":
      return PROMISE_ALL.test(source.getText(node)) ? [] : [node];
    case "MemberExpression":
      return awaitedCalls(source, node.object, seen);
    case "CallExpression":
      return [node.callee, ...PARSER.test(source.getText(node.callee)) ? node.arguments : []]
        .flatMap((part) => awaitedCalls(source, part, seen));
    case "ConditionalExpression":
      return [node.consequent, node.alternate].flatMap((part) => awaitedCalls(source, part, seen));
    case "LogicalExpression":
      return awaitedCalls(source, node.left, seen);
    case "Identifier": {
      const variable = findVariable(source.getScope(node), node.name);
      const definition = variable?.defs[0];
      if (variable === null || definition?.type !== "Variable") return [];
      const element = elementOfAll(definition.name, definition.node as ESTree.VariableDeclarator);
      if (element !== null) return [element];
      return variable.references.flatMap((reference) =>
        reference.isWrite() && reference.writeExpr != null ? awaitedCalls(source, reference.writeExpr as Node, seen) : []);
    }
    default:
      return [];
  }
}

/** What stands behind one name of `const [order, { rows }] = await Promise.all([first(), second()])`. */
function elementOfAll(name: Node, { id, init }: ESTree.VariableDeclarator): Node | null {
  const awaited = init === null ? null : plain(init);
  if (id.type !== "ArrayPattern" || awaited?.type !== "AwaitExpression" || awaited.argument.type !== "CallExpression") return null;
  const [list] = awaited.argument.arguments;
  if (list?.type !== "ArrayExpression") return null;
  return list.elements[id.elements.findIndex((element) => element !== null && element.range[1] >= name.range[1])] ?? null;
}

/** SQL texts and functions of this file that this piece of code uses or calls. */
export function reached(source: SourceCode, root: Node): { readonly functions: Node[]; readonly texts: string[] } {
  const functions: Node[] = [];
  const texts: string[] = [];
  const seen = new Set<Node>();
  const visit = (node: Node): void => {
    if (seen.has(node)) return;
    seen.add(node);
    const text = sqlTextOf(node);
    if (text !== null) texts.push(text);
    const target = definitionOf(source, node);
    if (target !== null && isFunction(target)) functions.push(target);
    if (target !== null && (isFunction(target) || sqlTextOf(target) !== null)) visit(target);
    const named = node.type === "MemberExpression" && !node.computed;
    forEachOwnAstChild(node, visit, (key) => !named || key !== "property");
  };
  visit(root);
  return { functions, texts };
}

/** What a name of this file stands for: a constant, a function, or a method called on `this`. */
function definitionOf(source: SourceCode, node: Node): Node | null {
  if (node.type === "Identifier") {
    const definition = findVariable(source.getScope(node), node.name)?.defs[0];
    if (definition?.type === "FunctionName") return definition.node;
    return definition?.type === "Variable" ? (definition.node as ESTree.VariableDeclarator).init : null;
  }
  if (node.type !== "MemberExpression" || node.object.type !== "ThisExpression") return null;
  const name = source.getText(node.property);
  for (let owner = parentOf(node); owner !== null; owner = parentOf(owner)) {
    if (owner.type !== "ClassBody") continue;
    const method = owner.body.find((member) => member.type === "MethodDefinition" && source.getText(member.key) === name);
    return method?.type === "MethodDefinition" ? method.value : null;
  }
  return null;
}

export function isFunction(node: Node): boolean {
  return node.type === "ArrowFunctionExpression" || node.type === "FunctionExpression" || node.type === "FunctionDeclaration";
}
