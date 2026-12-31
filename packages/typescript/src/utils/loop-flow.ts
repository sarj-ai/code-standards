/** @fileoverview loop-flow — which values, exits and later turns of a loop depend on something the loop awaited. */

import type { ESTree, Node, SourceCode, TsVariable } from "../types.js";
import { forEachAstChild, parentOf, unconditionallyTerminates, unwrapExpression } from "./ast.js";
import { findVariable, getPropertyName } from "./static-string.js";

export type Loop =
  | ESTree.DoWhileStatement
  | ESTree.ForInStatement
  | ESTree.ForOfStatement
  | ESTree.ForStatement
  | ESTree.WhileStatement;

/** A variable, the name of a global, or `this.name` for a field of the current object. */
export type Place = TsVariable | string;

interface Reads {
  readonly places: ReadonlySet<Place>;
  readonly awaits: boolean;
}

interface Write {
  readonly targets: ReadonlySet<Place>;
  readonly values: readonly Node[];
  readonly node: Node;
  /** How it writes: a new value, a change, or a method that may keep what it is given. */
  readonly kind: "change" | "maybeKeep" | "replace";
}

const COLLECTION_WRITES: ReadonlySet<string> = new Set(["add", "append", "enqueue", "push", "set", "splice", "unshift"]);
const LOG_RECEIVER = /^(?:console|log|logger)$/iu;

export function isLoop(node: Node) {
  return node.type === "ForOfStatement" || node.type === "ForStatement" || node.type === "ForInStatement" ||
    node.type === "WhileStatement" || node.type === "DoWhileStatement";
}

/** Whether `child` runs again on every turn of `loop`, unlike the list or the start value. */
export function runsEveryTurn(loop: Loop, child: Node): boolean {
  switch (loop.type) {
    case "ForStatement":
      return child !== loop.init;
    case "ForOfStatement":
    case "ForInStatement":
      return child === loop.body;
    case "DoWhileStatement":
    case "WhileStatement":
      return true;
    default:
      void (loop satisfies never);
      return true;
  }
}

export interface LoopFlow {
  readonly readsTurn: (node: Node) => boolean;
  /** Whether the condition can only change because time passed or an earlier turn did something. */
  readonly waitsForState: (test: Node) => boolean;
  /** Whether `node` reads, or runs only because of, something an earlier turn awaited. */
  readonly needsEarlierTurn: (node: Node) => boolean;
  /** Whether an exit of the loop is taken because of an awaited result, a failure or a changed state. A `throw` counts only for a state that earlier turns changed. */
  readonly stopsEarly: () => boolean;
  /** Whether the loop always ends after `node`, so that it runs once. */
  readonly runsOnce: (node: Node) => boolean;
  readonly isWrittenInBody: (variable: TsVariable) => boolean;
}

/** `heads` are the places that name this turn's item, such as the variable of `for...of`. */
export function traceLoop(loop: Loop, heads: Iterable<Place>, source: SourceCode): LoopFlow {
  return new TracedLoop(loop, heads, source);
}

class TracedLoop implements LoopFlow {
  readonly #loop: Loop;
  readonly #source: SourceCode;
  readonly #reads = new WeakMap<Node, Reads>();
  readonly #writes: Write[] = [];
  readonly #exits: Node[] = [];
  readonly #awaited: ReadonlySet<Place>;
  readonly #carried: ReadonlySet<Place>;
  readonly #turn: ReadonlySet<Place>;

  constructor(loop: Loop, heads: Iterable<Place>, source: SourceCode) {
    this.#loop = loop;
    this.#source = source;
    this.#collect(loop.body, false);
    this.#turn = this.#spread(new Set(heads), (write, turn) =>
      [...write.targets].every((place) => this.#belongsToTurn(place)) && write.values.some((value) => this.#readsAny(value, turn)));
    this.#awaited = this.#spread(new Set(), (write, awaited) =>
      write.values.some((value) => this.#comesFrom(value, awaited)) || write.kind !== "maybeKeep" && this.#hangsOn(write.node, awaited));
    const kept = [...this.#awaited].filter((place) => !this.#belongsToTurn(place));
    this.#carried = this.#spread(new Set(kept), (write, carried) => write.values.some((value) => this.#readsAny(value, carried)));
  }

  readsTurn(node: Node): boolean {
    return this.#readsAny(node, this.#turn);
  }

  waitsForState(test: Node): boolean {
    return this.#comesFrom(test, this.#awaited) ||
      parentOf(test)?.type !== "ForOfStatement" && this.#read(test).places.size > 0 && !this.readsTurn(test);
  }

  needsEarlierTurn(node: Node): boolean {
    return this.#readsAny(node, this.#carried) ||
      this.#conditions(node).some((test) => this.#readsAny(test, this.#carried));
  }

  stopsEarly(): boolean {
    return this.#exits.some((exit) => {
      if (exit.type === "YieldExpression") return true;
      if (exit.type === "ThrowStatement") return this.needsEarlierTurn(exit);
      const conditions = this.#conditions(exit);
      return conditions.length === 0 || conditions.some((test) => this.waitsForState(test)) || this.#dependsOnFailure(exit);
    });
  }

  runsOnce(node: Node): boolean {
    for (let child = node, parent = parentOf(node); parent !== null; child = parent, parent = parentOf(parent)) {
      if (this.#leaves(child)) return true;
      if (parent === this.#loop) return false;
    }
    return false;
  }

  isWrittenInBody(variable: TsVariable): boolean {
    return this.#writes.some((write) => write.kind !== "maybeKeep" && write.targets.has(variable));
  }

  #collect(node: Node, nested: boolean): void {
    this.#recordWrite(node);
    if (!nested && this.#isExit(node)) this.#exits.push(node);
    forEachAstChild(node, this.#source.visitorKeys, (child) => {
      this.#collect(child, nested || isFunction(child));
    });
  }

  #recordWrite(node: Node): void {
    switch (node.type) {
      case "VariableDeclarator":
        if (node.init !== null) this.#addWrite(node.id, [node.init], node, "replace");
        break;
      case "AssignmentExpression":
        this.#addWrite(node.left, [node.right], node, node.operator === "=" && node.left.type !== "MemberExpression" ? "replace" : "change");
        break;
      case "UpdateExpression":
        this.#addWrite(node.argument, [], node, "change");
        break;
      case "ForOfStatement":
      case "ForInStatement":
        this.#addWrite(node.left, [node.type === "ForOfStatement" && node.await ? node : node.right], node, "change");
        break;
      case "CallExpression": {
        const callee = unwrapExpression(node.callee);
        if (callee.type !== "MemberExpression" || parentOf(node)?.type === "AwaitExpression") break;
        if (COLLECTION_WRITES.has(getPropertyName(callee) ?? "")) this.#addWrite(callee.object, node.arguments, node, "change");
        else if (mayKeepState(callee.object, this.#source)) this.#addWrite(callee.object, node.arguments, node, "maybeKeep");
        break;
      }
      default:
    }
  }

  #addWrite(target: Node, values: readonly Node[], node: Node, kind: Write["kind"]): void {
    this.#writes.push({ targets: writtenPlaces(target, this.#source), values, node, kind });
  }

  #isExit(node: Node): boolean {
    return node.type === "ReturnStatement" || node.type === "YieldExpression" || node.type === "ThrowStatement" ||
      node.type === "BreakStatement" && this.#leavesLoop(node);
  }

  /** Whether `break` or `continue` ends this loop and not one inside it. */
  #leavesLoop(jump: ESTree.BreakStatement | ESTree.ContinueStatement): boolean {
    const label = jump.label?.name;
    for (let node = parentOf(jump); node !== null; node = parentOf(node)) {
      if (label !== undefined) {
        if (node.type === "LabeledStatement" && node.label.name === label) {
          return node.range[0] <= this.#loop.range[0] && (jump.type === "BreakStatement" || node.body !== this.#loop);
        }
      } else if (isLoop(node) || node.type === "SwitchStatement") {
        return node === this.#loop && jump.type === "BreakStatement";
      }
    }
    return false;
  }

  #leaves(node: Node): boolean {
    switch (node.type) {
      case "ReturnStatement":
      case "ThrowStatement":
        return true;
      case "BreakStatement":
      case "ContinueStatement":
        return this.#leavesLoop(node);
      case "BlockStatement":
        return node.body.some((statement) => this.#leaves(statement));
      case "SwitchCase":
        return node.consequent.some((statement) => this.#leaves(statement));
      case "IfStatement":
        return node.alternate !== null && this.#leaves(node.consequent) && this.#leaves(node.alternate);
      default:
        return false;
    }
  }

  /** The tests that decide whether `node` runs in a turn, up to the loop. */
  #conditions(node: Node): readonly Node[] {
    const tests: Node[] = [];
    for (let child = node, parent = parentOf(node); parent !== null && child !== this.#loop; child = parent, parent = parentOf(parent)) {
      const statements = statementsOf(parent);
      for (const earlier of statements.slice(0, Math.max(0, statements.indexOf(child)))) {
        if (earlier.type === "IfStatement" && (unconditionallyTerminates(earlier.consequent) ||
          earlier.alternate !== null && unconditionallyTerminates(earlier.alternate))) tests.push(earlier.test);
      }
      if (parent !== this.#loop) tests.push(...testsOf(parent, child));
    }
    return tests;
  }

  /** An exit after an `await` in a `try` that swallows the failure is a retry; one in the `catch` stops at a failure. */
  #dependsOnFailure(exit: Node): boolean {
    for (let child = exit, parent = parentOf(exit); parent !== null && child !== this.#loop; child = parent, parent = parentOf(parent)) {
      if (parent.type !== "TryStatement" || parent.handler === null || !this.#read(parent.block).awaits) continue;
      if (child === parent.handler || child === parent.block && !this.#leaves(parent.handler.body)) return true;
    }
    return false;
  }

  /** Whether an awaited value or a failed `await` decides that `node` runs. */
  #hangsOn(node: Node, awaited: ReadonlySet<Place>): boolean {
    if (this.#conditions(node).some((test) => this.#comesFrom(test, awaited))) return true;
    for (let child = node, parent = parentOf(node); parent !== null && child !== this.#loop; child = parent, parent = parentOf(parent)) {
      if (parent.type === "TryStatement" && child === parent.handler && this.#read(parent.block).awaits) return true;
    }
    return false;
  }

  /** Whether the place starts anew in every turn: declared in the body, or given a new value before anything reads it. */
  #belongsToTurn(place: Place): boolean {
    const { body } = this.#loop;
    if (typeof place === "string") return false;
    if (place.defs.some(({ name }) => name.range[0] >= body.range[0] && name.range[1] <= body.range[1])) return true;
    const inside = place.references.map(({ identifier }) => identifier)
      .filter(({ range }) => range[0] >= body.range[0] && range[1] <= body.range[1]);
    const first = this.#writes.find((write) => write.kind === "replace" && write.targets.has(place) &&
      parentOf(write.node)?.type === "ExpressionStatement" && parentOf(parentOf(write.node) ?? write.node) === body);
    return first !== undefined && !first.values.some((value) => this.#read(value).places.has(place)) &&
      inside.every(({ range }) => range[0] >= first.node.range[0]);
  }

  /** Add the targets of every write that `matches` until nothing new appears. */
  #spread(places: Set<Place>, matches: (write: Write, places: ReadonlySet<Place>) => boolean): ReadonlySet<Place> {
    let size = -1;
    while (size !== places.size) {
      ({ size } = places);
      for (const write of this.#writes) {
        if (matches(write, places)) for (const target of write.targets) places.add(target);
      }
    }
    return places;
  }

  #comesFrom(node: Node, awaited: ReadonlySet<Place>): boolean {
    return this.#read(node).awaits || this.#readsAny(node, awaited);
  }

  #readsAny(node: Node, places: ReadonlySet<Place>): boolean {
    return !this.#read(node).places.isDisjointFrom(places);
  }

  #read(node: Node): Reads {
    const known = this.#reads.get(node);
    if (known !== undefined) return known;
    const reads = readPlaces(node, this.#source);
    this.#reads.set(node, reads);
    return reads;
  }
}

function readPlaces(root: Node, source: SourceCode): Reads {
  const places = new Set<Place>();
  let awaits = false;
  const visit = (node: Node): void => {
    if (node.type === "AwaitExpression" || node.type === "ForOfStatement" && node.await) awaits = true;
    if (node.type === "Identifier") {
      places.add(findVariable(source.getScope(node), node.name) ?? node.name);
      return;
    }
    if (node.type === "MemberExpression" && !node.computed) {
      if (node.object.type === "ThisExpression") places.add(fieldName(node));
      visit(node.object);
      return;
    }
    if (node.type === "Property" && !node.computed) {
      visit(node.value);
      return;
    }
    forEachAstChild(node, source.visitorKeys, (child) => {
      if (!child.type.startsWith("TS") || unwrapExpression(child) !== child) visit(child);
    });
  };
  visit(root);
  return { places, awaits };
}

/** The variables a pattern or a member assignment changes. */
export function writtenPlaces(target: Node, source: SourceCode): ReadonlySet<Place> {
  const places = new Set<Place>();
  const visit = (node: Node): void => {
    const value = unwrapExpression(node);
    switch (value.type) {
      case "Identifier":
        places.add(findVariable(source.getScope(value), value.name) ?? value.name);
        break;
      case "MemberExpression":
        if (value.object.type === "ThisExpression") places.add(fieldName(value));
        else visit(value.object);
        break;
      case "VariableDeclaration":
        for (const { id } of value.declarations) visit(id);
        break;
      case "ObjectPattern":
        for (const property of value.properties) visit(property.type === "RestElement" ? property.argument : property.value);
        break;
      case "ArrayPattern":
        for (const element of value.elements) if (element !== null) visit(element);
        break;
      case "AssignmentPattern":
        visit(value.left);
        break;
      case "RestElement":
        visit(value.argument);
        break;
      default:
    }
  };
  visit(target);
  return places;
}

function fieldName(member: ESTree.MemberExpression): string {
  return `this.${member.property.type === "PrivateIdentifier" ? `#${member.property.name}` : getPropertyName(member) ?? ""}`;
}

/** An object of this call or a field of the current object. Globals, imports, module constants and loggers keep nothing for a later turn. */
function mayKeepState(node: Node, source: SourceCode): boolean {
  if (node.type === "Identifier") {
    const scope = findVariable(source.getScope(node), node.name)?.scope.type;
    return !LOG_RECEIVER.test(node.name) && scope !== undefined && scope !== "global" && scope !== "module";
  }
  if (node.type !== "MemberExpression" || node.object.type !== "ThisExpression") return false;
  return node.property.type !== "Identifier" && node.property.type !== "PrivateIdentifier" || !LOG_RECEIVER.test(node.property.name);
}

export function statementsOf(node: Node): readonly Node[] {
  if (node.type === "BlockStatement") return node.body;
  return node.type === "SwitchCase" ? node.consequent : [];
}

function testsOf(parent: Node, child: Node): readonly Node[] {
  switch (parent.type) {
    case "IfStatement":
    case "ConditionalExpression":
      return [parent.test];
    case "LogicalExpression":
      return child === parent.right ? [parent.left] : [];
    case "AssignmentExpression":
      return parent.operator.length > 2 && child === parent.right && /^(?:&&|\|\||\?\?)/u.test(parent.operator) ? [parent.left] : [];
    case "SwitchStatement":
      return [parent.discriminant];
    case "WhileStatement":
      return [parent.test];
    case "ForStatement":
      return parent.test === null || child === parent.init ? [] : [parent.test];
    case "ForOfStatement":
    case "ForInStatement":
      return child === parent.body ? [parent.right] : [];
    default:
      return [];
  }
}

export function isFunction(node: Node): boolean {
  return node.type === "ArrowFunctionExpression" || node.type === "FunctionExpression" || node.type === "FunctionDeclaration";
}
