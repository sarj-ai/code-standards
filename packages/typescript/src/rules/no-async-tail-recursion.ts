/** @fileoverview no-async-tail-recursion — report async functions that take their next turn by calling themselves last, where a loop with `await` says the same. */

import { defineRule, type ESTree, type Node, type SourceCode, tsReference, tsVariable } from "../types.js";
import { forEachAstChild, outerExpression, parentOf } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isFunction, isLoop, statementsOf } from "../utils/loop-flow.js";
import { isGeneratedFile } from "../utils/paths.js";
import { isConstDeclaration, stableValueBinding, typeOnlyReference } from "../utils/stable-value-binding.js";
import { getPropertyName } from "../utils/static-string.js";

const NAME = "no-async-tail-recursion";
const SUMMARY = "Repeat async work with a loop instead of a function that calls itself.";

type AsyncFunction = ESTree.ArrowFunctionExpression | ESTree.Function;

export default defineRule({
  meta: {
    type: "suggestion",
    docs: { description: SUMMARY, url: docsUrl(NAME) },
    schema: [],
    messages: {
      loop: "This async function repeats by calling itself. Write a for or while loop with await, and keep the cursor or counter in a local variable. For list items that do not need each other, start them together with a limit instead.",
    },
  },
  createOnce(context) {
    const check = (node: AsyncFunction): void => {
      const { body } = node;
      if (!node.async || body === null) return;
      const uses = selfUses(node, context.sourceCode).filter(({ range }) => range[0] >= body.range[0] && range[1] <= body.range[1]);
      const [first] = uses;
      if (first === undefined || !uses.some((use) => waitsBefore(use, body, context.sourceCode)) || uses.every((use) => runsOnceMore(use, node, context.sourceCode)) || !uses.every((use) => isLastAct(use, body, context.sourceCode))) return;
      context.report({ node: first, messageId: "loop" });
    };
    return {
      before() {
        return isGeneratedFile({ filename: context.filename, cwd: context.cwd }, context.sourceCode.text) ? false : undefined;
      },
      ArrowFunctionExpression: check,
      FunctionDeclaration: check,
      FunctionExpression: check,
    };
  },
});

/** Every place that names the function: its own name, the constant that holds it, or `this.name` for a class member. */
function selfUses(owner: AsyncFunction, source: SourceCode): readonly Node[] {
  const holder = parentOf(outerExpression(owner));
  if (holder?.type === "MethodDefinition" || holder?.type === "PropertyDefinition") {
    return holder.computed || holder.decorators.length > 0 ? [] : memberUses(owner, source.getText(holder.key), source);
  }
  const constant = holder?.type === "VariableDeclarator" && holder.id.type === "Identifier" && isConstDeclaration(parentOf(holder)) ? holder : null;
  return [owner, ...constant === null ? [] : [constant]]
    .flatMap((declaration) => source.getDeclaredVariables(declaration))
    .filter(({ defs }) => defs.some(({ type }) => type !== "Parameter"))
    .flatMap(({ references }) => references.filter((reference) => !typeOnlyReference(tsReference(reference))))
    .map(({ identifier }) => identifier);
}

function memberUses(owner: AsyncFunction, name: string, source: SourceCode): readonly Node[] {
  const uses: Node[] = [];
  const visit = (node: Node): void => {
    if (node.type === "MemberExpression" && !node.computed && node.object.type === "ThisExpression" && source.getText(node.property) === name) uses.push(node);
    forEachAstChild(node, source.visitorKeys, visit);
  };
  visit(owner);
  return uses;
}

/** Without a wait before the call no turn has happened yet: the function only starts over with other input. */
function waitsBefore(use: Node, body: Node, source: SourceCode): boolean {
  const visit = (node: Node): boolean => !isFunction(node) && node.range[0] < use.range[0] &&
    ((node.type === "AwaitExpression" || node.type === "ForOfStatement" && node.await) && node.range[1] <= use.range[0] ||
      forEachAstChild(node, source.visitorKeys, visit));
  return visit(body);
}

function selfCall(use: Node): ESTree.CallExpression | null {
  const call = parentOf(use);
  return call?.type === "CallExpression" && call.callee === use ? call : null;
}

/** One extra run, not a next turn: the call passes `true` or `false`, or a constant or nothing for one parameter while the others stay the same. */
function runsOnceMore(use: Node, owner: AsyncFunction, source: SourceCode): boolean {
  const passed = selfCall(use)?.arguments ?? [];
  return passed.some((argument) => isBoolean(argument) ||
    argument.type === "ObjectExpression" && argument.properties.some((property) => property.type === "Property" && isBoolean(property.value))) ||
    (passed.length < owner.params.length || passed.some(isConstant)) && passed.every((argument, index) => isConstant(argument) || isOwnParameter(argument, owner.params[index], owner, source));
}

function isBoolean(node: Node): boolean {
  return node.type === "Literal" && typeof node.value === "boolean" || node.type === "UnaryExpression" && node.operator === "!";
}

function isConstant(node: Node): boolean {
  return node.type === "Literal" || node.type === "Identifier" && node.name === "undefined" ||
    node.type === "MemberExpression" && node.object.type === "Identifier" && /^[A-Z]/u.test(node.object.name) ||
    node.type === "ObjectExpression" && node.properties.every((property) => property.type === "Property" && isConstant(property.value));
}

function isOwnParameter(argument: Node, parameter: Node | undefined, owner: AsyncFunction, source: SourceCode): boolean {
  const name = parameter?.type === "AssignmentPattern" ? parameter.left : parameter;
  const variable = source.getDeclaredVariables(owner).map(tsVariable).find(({ defs }) => defs.some((definition) => definition.name === name));
  return variable !== undefined && stableValueBinding(variable) && variable.references.some(({ identifier }) => identifier === argument);
}

/** Whether nothing of this run happens after the call, apart from adding its result to the end of a list or object. */
function isLastAct(use: Node, body: Node, source: SourceCode): boolean {
  const call = selfCall(use);
  if (call === null) return false;
  let waits = false;
  let node = outerExpression(call);
  while (node !== body) {
    const parent = parentOf(node);
    if (parent?.type === "ReturnStatement" || parent?.type === "ExpressionStatement") {
      return (waits || parent.type === "ReturnStatement") && endsRun(parent, body, waits);
    }
    const result = parent === null ? null : resultWith(node, parent, source);
    if (result === null) return false;
    waits ||= parent?.type === "AwaitExpression" || parent?.type === "YieldExpression";
    node = outerExpression(result);
  }
  return true;
}

/** The expression that `value` becomes without further work, or null when `parent` does more with it. */
function resultWith(value: Node, parent: Node, source: SourceCode): Node | null {
  switch (parent.type) {
    case "AwaitExpression":
      return parent;
    case "YieldExpression":
      return parent.delegate ? parent : null;
    case "ConditionalExpression":
      return parent.test === value ? null : parent;
    case "LogicalExpression":
      return parent.left === value ? null : parent;
    case "CallExpression":
      return endsCallTo("concat", parent, value) ? parent : null;
    case "SpreadElement":
      return listEndingWith(parent);
    case "VariableDeclarator":
      return readInNextReturn(parent, source);
    default:
      return null;
  }
}

function listEndingWith(spread: ESTree.SpreadElement): Node | null {
  const list = parentOf(spread);
  if (list?.type === "CallExpression") return endsCallTo("push", list, spread) ? list : null;
  if (list?.type === "ArrayExpression") return list.elements.at(-1) === spread ? list : null;
  return list?.type === "ObjectExpression" && list.properties.at(-1) === spread ? list : null;
}

/** `items.concat(last)` or `items.push(first, last)` */
function endsCallTo(name: string, { arguments: passed, callee }: ESTree.CallExpression, last: Node): boolean {
  return passed.at(-1) === last && callee.type === "MemberExpression" && getPropertyName(callee) === name;
}

/** The only read of `rest` in `const rest = await self(); return [...items, ...rest];` */
function readInNextReturn(declarator: ESTree.VariableDeclarator, source: SourceCode): Node | null {
  const declaration = parentOf(declarator);
  const next = declaration === null ? undefined : statementAfter(declaration);
  const reads = source.getDeclaredVariables(declarator).flatMap(({ references }) => references).filter((reference) => reference.isRead());
  const [read] = reads;
  if (declarator.id.type !== "Identifier" || next?.type !== "ReturnStatement" || reads.length !== 1 || read === undefined) return null;
  return read.identifier;
}

/** Whether the function is over after `statement`: no loop, `catch`, `finally` or later statement follows on its path. */
function endsRun(statement: Node, body: Node, waits: boolean): boolean {
  let leaves: "function" | "switch" | null = statement.type === "ReturnStatement" ? "function" : null;
  for (let child = statement, parent = parentOf(child); parent !== null && child !== body; child = parent, parent = parentOf(parent)) {
    if (isLoop(parent) || isFunction(parent) || parent.type === "TryStatement" && handlesEndOf(child, parent, waits) || freesAfter(child, parent)) return false;
    if (leaves === "switch" && parent.type === "SwitchStatement") leaves = null;
    else if (leaves === null) {
      const next = statementAfter(child);
      if (next?.type === "ReturnStatement" && (next.argument === null || next.argument.type === "Identifier")) leaves = "function";
      else if (next?.type === "BreakStatement" && next.label === null) leaves = "switch";
      else if (next !== undefined) return false;
    }
  }
  return true;
}

/** Whether a `finally` runs after `part`, or a `catch` would see a failure of the awaited call in it. */
function handlesEndOf(part: Node, statement: ESTree.TryStatement, waits: boolean): boolean {
  return statement.finalizer !== null || waits && part === statement.block;
}

/** Whether the block still holds what a `using` before `part` took. A loop would free it before the next turn. */
function freesAfter(part: Node, block: Node): boolean {
  return statementsOf(block).some((statement) => statement.type === "VariableDeclaration" && statement.kind.endsWith("using") && statement.range[1] <= part.range[0]);
}

function statementAfter(node: Node): Node | undefined {
  const parent = parentOf(node);
  if (parent === null) return undefined;
  const siblings = parent.type === "SwitchStatement" ? parent.cases : statementsOf(parent);
  return siblings[siblings.findIndex((sibling) => sibling === node) + 1];
}
