/** @fileoverview no-repeated-search — a search through a list that already ran in the same function gives the same answer again. */

import { defineRule, type ESTree, type Node, type SourceCode, type TsVariable } from "../types.js";
import { contains, forEachAstChild, isFunction, outerExpression, parentOf, unwrapExpression, variablesIn } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isLoop } from "../utils/loop-flow.js";
import { isGeneratedFile } from "../utils/paths.js";
import { isBuiltInRead, isPure, isReadableGlobal } from "../utils/pure-call.js";
import { sameTokens, textWithoutSpaces } from "../utils/same-tokens.js";
import { enclosingFunction } from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName } from "../utils/static-string.js";

const NAME = "no-repeated-search";
const SEARCHES: ReadonlySet<string> = new Set(["filter", "find", "findIndex", "findLast", "findLastIndex", "some"]);

export default defineRule({
  meta: {
    type: "suggestion",
    docs: { description: "Do not run the same search through a list twice in one function.", url: docsUrl(NAME) },
    schema: [],
    messages: {
      repeated: "The same `{{method}}` already ran earlier in this function, and nothing it reads has changed since. Keep that result in a `const` and use it here too.",
    },
  },
  createOnce(context) {
    const seen = new Set<string>();
    const repeated = new Set<string>();
    return {
      before() {
        seen.clear();
        repeated.clear();
        return !isGeneratedFile(context, context.sourceCode.text);
      },
      // Keeps no nodes: each would hold on to the whole tree.
      CallExpression(node) {
        const key = searchKey(node, context.sourceCode);
        if (key !== null) (seen.has(key) ? repeated : seen).add(key);
      },
      "Program:exit"(program) {
        if (repeated.size === 0) return;
        const searches = Map.groupBy(searchesIn(program, repeated, context.sourceCode), (node) => searchKey(node, context.sourceCode));
        const repeats = [...searches.values()].flatMap((same) => firstRepeat(same, context.sourceCode) ?? []);
        for (const second of repeats) {
          if (repeats.some((other) => other !== second && contains(other, second))) continue;
          context.report({ node: second, messageId: "repeated", data: { method: methodName(second) } });
        }
      },
    };
  },
});

function methodName(call: ESTree.CallExpression | ESTree.NewExpression): string {
  const callee = unwrapExpression(call.callee);
  return callee.type === "MemberExpression" ? getPropertyName(callee) ?? "" : "";
}

/** The function and the code of a search, or null for any other call. */
function searchKey(call: ESTree.CallExpression, source: SourceCode): string | null {
  const [callback] = call.arguments;
  if (callback === undefined || !isFunction(callback) || !SEARCHES.has(methodName(call))) return null;
  const owner = enclosingFunction(call);
  return owner && `${owner.range[0]} ${textWithoutSpaces(call, source)}`;
}

function searchesIn(node: Node, keys: ReadonlySet<string | null>, source: SourceCode): ESTree.CallExpression[] {
  const found = node.type === "CallExpression" && keys.has(searchKey(node, source)) ? [node] : [];
  forEachAstChild(node, source.visitorKeys, (child) => { found.push(...searchesIn(child, keys, source)); });
  return found;
}

function firstRepeat(same: readonly ESTree.CallExpression[], source: SourceCode): ESTree.CallExpression | undefined {
  const [sample] = same;
  if (sample === undefined || !isPure(sample, source) || makesValues(sample, source)) return undefined;
  return same.find((second, index) => same.slice(0, index).some((first) => isRepeat(first, second, source)));
}

/** Whether a callback in the search makes the values of a result, which would then be new objects each time. */
function makesValues(node: Node, source: SourceCode): boolean {
  return node.type === "CallExpression" && /^(?:flatMap|map|reduce(?:Right)?)$/u.test(methodName(node)) ||
    forEachAstChild(node, source.visitorKeys, (child) => makesValues(child, source));
}

function isRepeat(first: ESTree.CallExpression, second: ESTree.CallExpression, source: SourceCode): boolean {
  if (!sameTokens(first, second, source) || !alwaysRunsBefore(first, second, source) ||
    methodName(first) === "filter" && !isUsedUp(first, source) && !isUsedUp(second, source)) return false;
  const owner = enclosingFunction(second);
  const reads = readsOf(second, source);
  return reads !== null && readsOf(first, source)?.symmetricDifference(reads).size === 0 &&
    [...reads].every(({ references }) => references.every((use) => !use.isWrite() || use.init === true || enclosingFunction(use.identifier) === owner)) &&
    !new Between(first, second, reads, source).mayChange();
}

function alwaysRunsBefore(first: Node, second: Node, source: SourceCode): boolean {
  let child = first;
  for (let parent = parentOf(first); parent !== null; child = parent, parent = parentOf(parent)) {
    if (contains(parent, second)) return !isOneWay(parent, child);
    if (maySkip(parent, child, source)) return false;
  }
  return false;
}

/** Whether `child` is one of several ways through `parent`. */
function isOneWay(parent: Node, child: Node): boolean {
  switch (parent.type) {
    case "ConditionalExpression":
    case "IfStatement":
      return child !== parent.test;
    case "ForStatement":
      return child === parent.update;
    case "TryStatement":
      return child !== parent.finalizer;
    case "DoWhileStatement":
      return true;
    default:
      return false;
  }
}

/** Whether the code after `parent` can run although `child` did not. */
function maySkip(parent: Node, child: Node, source: SourceCode): boolean {
  switch (parent.type) {
    case "AssignmentPattern":
    case "LogicalExpression":
      return child === parent.right;
    case "AssignmentExpression":
      return /^(?:&&|\|\||\?\?)/u.test(parent.operator);
    case "CallExpression":
      return child !== parent.callee && (parent.optional || source.getText(parent.callee).includes("?."));
    case "MemberExpression":
      return child !== parent.object && (parent.optional || source.getText(parent.object).includes("?."));
    case "ForStatement":
      return child !== parent.init && child !== parent.test;
    case "ForInStatement":
    case "ForOfStatement":
      return child !== parent.right;
    case "WhileStatement":
      return child !== parent.test;
    case "LabeledStatement":
    case "PropertyDefinition":
    case "SwitchCase":
      return true;
    default:
      return isOneWay(parent, child);
  }
}

/** Whether the new list is read on the spot, so that no later code can see or change it. */
function isUsedUp(call: ESTree.CallExpression, source: SourceCode): boolean {
  const value = outerExpression(call);
  const parent = parentOf(value);
  switch (parent?.type) {
    case "BinaryExpression":
    case "SpreadElement":
    case "TemplateLiteral":
    case "UnaryExpression":
      return true;
    case "ForOfStatement":
      return parent.right === value;
    case "JSXExpressionContainer":
      return parentOf(parent)?.type !== "JSXAttribute";
    case "MemberExpression":
      return parent.object === value && (parentOf(parent)?.type !== "CallExpression" || isPure(parentOf(parent) ?? parent, source));
    default:
      return false;
  }
}

/** Every variable of the surrounding code that the search reads, or null if it reads something else. */
function readsOf(search: Node, source: SourceCode): ReadonlySet<TsVariable> | null {
  const reads = new Set<TsVariable>();
  for (const identifier of variablesIn(search, source)) {
    const variable = findVariable(source.getScope(identifier), identifier.name);
    if (variable === null || variable.defs.length === 0) {
      if (!isReadableGlobal(identifier.name)) return null;
    } else if (!variable.defs.some(({ name }) => contains(search, name))) {
      reads.add(variable);
    }
  }
  return reads;
}

/** What runs after the first search and before the second one. */
class Between {
  readonly #first: Node;
  readonly #second: ESTree.CallExpression;
  readonly #reads: ReadonlySet<TsVariable>;
  readonly #source: SourceCode;

  constructor(first: Node, second: ESTree.CallExpression, reads: ReadonlySet<TsVariable>, source: SourceCode) {
    this.#first = first;
    this.#second = second;
    this.#reads = reads;
    this.#source = source;
  }

  mayChange(): boolean {
    let common: Node | null = this.#first;
    while (common !== null && !contains(common, this.#second)) common = parentOf(common);
    return common !== null && this.#visitAround(common);
  }

  /** Visits a node that contains the second search. A loop may have changed the list on an earlier turn. */
  #visitAround(node: Node): boolean {
    const repeats = isLoop(node);
    return repeats && this.#hasEffect(node) || forEachAstChild(node, this.#source.visitorKeys, (child) => {
      if (contains(child, this.#second) && !repeats) return this.#visitAround(child);
      return (repeats || child.range[0] < this.#second.range[0]) && this.#visit(child);
    });
  }

  #visit(node: Node): boolean {
    if (node.range[1] <= this.#first.range[0] || isFunction(node) && parentOf(node)?.type !== "CallExpression") return false;
    return this.#hasEffect(node) || this.#mayNarrow(node) || forEachAstChild(node, this.#source.visitorKeys, (child) => this.#visit(child));
  }

  #hasEffect(node: Node): boolean {
    switch (node.type) {
      case "AwaitExpression":
      case "ImportExpression":
      case "TaggedTemplateExpression":
      case "YieldExpression":
        return true;
      case "AssignmentExpression":
        return this.#writes(node.left);
      case "UpdateExpression":
        return this.#writes(node.argument);
      case "UnaryExpression":
        return node.operator === "delete";
      case "ForInStatement":
      case "ForOfStatement":
        return node.type === "ForOfStatement" && node.await || node.left.type !== "VariableDeclaration" && this.#writes(node.left);
      case "CallExpression":
      case "NewExpression":
        return this.#callChanges(node);
      default:
        return false;
    }
  }

  #writes(target: Node): boolean {
    const place = unwrapExpression(target);
    if (place.type !== "Identifier") return true;
    const variable = findVariable(this.#source.getScope(place), place.name);
    return variable !== null && this.#reads.has(variable);
  }

  /** Whether `node` is a test after which the list may have a narrower type than a `const` above it would have. */
  #mayNarrow(node: Node): boolean {
    const parent = parentOf(node);
    const isTest = parent?.type === "SwitchStatement" ? parent.discriminant === node :
      parent?.type === "LogicalExpression" ? parent.left === node : parent !== null && "test" in parent && parent.test === node;
    if (!isTest) return false;
    const lists = this.#variables(this.#second.callee);
    return this.#variables(node).some((variable) => lists.some((list) => list === variable || patternOf(list) !== null && patternOf(list) === patternOf(variable)));
  }

  /** The variables named in `node` after the first search, except where only a length is read. */
  #variables(node: Node): readonly TsVariable[] {
    return variablesIn(node, this.#source)
      .filter(({ range: [start, end] }) => start >= this.#first.range[1] && !/^(?:\??\.\w+)*?\??\.length\b/u.test(this.#source.text.slice(end)))
      .flatMap((identifier) => findVariable(this.#source.getScope(identifier), identifier.name) ?? []);
  }

  #callChanges(call: ESTree.CallExpression | ESTree.NewExpression): boolean {
    const callee = unwrapExpression(call.callee);
    const isLog = callee.type === "MemberExpression" && callee.object.type === "Identifier" && callee.object.name === "console";
    // A built-in read whose answer nobody uses, as in `room.join(user);`, is a method of another kind with the same name.
    const holder = parentOf(outerExpression(call));
    const statement = holder?.type === "ChainExpression" ? parentOf(holder) : holder;
    const isUnread = statement?.type === "ExpressionStatement" && !call.arguments.some(isFunction);
    return !isLog && (isUnread || !isBuiltInRead(call, this.#source));
  }
}

/** The outermost pattern such as `{ kind, rows }` that declares the variable. */
function patternOf(variable: TsVariable): Node | null {
  let pattern: Node | null = null;
  for (let around = variable.defs[0]?.name.parent ?? null; around !== null && /Pattern$|^Property$|^RestElement$/u.test(around.type); around = parentOf(around)) {
    pattern = around;
  }
  return pattern;
}
