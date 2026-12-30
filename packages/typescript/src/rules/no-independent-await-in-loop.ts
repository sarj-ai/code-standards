/** @fileoverview no-independent-await-in-loop — report loops that wait for each item although no turn needs an earlier one. */

import { defineRule, type ESTree, type Node, type SourceCode, type TsVariable } from "../types.js";
import { forEachAstChild, parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isFunction, isLoop, type Loop, type LoopFlow, runsEveryTurn, traceLoop, writtenPlaces } from "../utils/loop-flow.js";
import { isGeneratedFile, isStoryFile } from "../utils/paths.js";
import { findVariable, getPropertyName, staticString, staticValue } from "../utils/static-string.js";

const NAME = "no-independent-await-in-loop";
const SUMMARY = "Run independent items together instead of waiting for each one in a loop.";

const PAUSE = /^(?:sleep|delay|wait|pause|throttle|setTimeout|waitForTimeout)(?:Ms|Seconds)?$/u;
const FAN_OUT = /^(?:p(?:All|Map)|(?:map|each|all|forEach)\w*Limit)$|concurren/iu;
const CHUNK = /(?:batch|chunk)(?:es|s)?\b/iu;
const CHUNK_LIST = /(?:batches|chunks)$/iu;
const CHUNKING_CALL = /chunk|^batched?$|Batches$/iu;
const STEP_METHOD = /^(?:apply|down|execute|migrate|run|up)$/u;
const TRANSACTION_NAME = /^#?(?:transaction|trx|tx)$/u;
const TRANSACTION_TYPE = /\b(?:ClientBase|PoolClient|Queryable\w*|TransactionClient|\w*Transaction)\b(?!\[)/u;
const ORDERED_WRITE = /^write(?:ln|SSE)?$/u;
const ITERATOR_TYPE = /\b(?:\w*Iterator|Generator)\b/u;
const REVERSAL = /^(?:toReversed|reverse)$/u;
const ITERATOR_METHODS: ReadonlySet<string> = new Set(["entries", "keys", "values"]);

type Awaiting = ESTree.AwaitExpression | ESTree.ForOfStatement;

interface Walk {
  /** What names the item of this turn: the variable of `for...of`, the counter or the queue. */
  readonly heads: ReadonlySet<TsVariable | string>;
  /** A counter or queue that the turns use up, or a list that may be an iterator. */
  readonly source: TsVariable | null;
  readonly takesFrom: "counter" | "list" | "queue";
}

export default defineRule({
  meta: {
    type: "suggestion",
    docs: { description: SUMMARY, url: docsUrl(NAME) },
    schema: [],
    messages: {
      independent: "Each turn waits for the one before it, but needs nothing from it. Send one request for all items, or start them together with a limit. If the order matters, say why in a disable comment.",
    },
  },
  createOnce(context) {
    const loops = new Map<Loop, Awaiting[]>();
    const add = (node: Awaiting): void => {
      for (const loop of loopsAround(node)) loops.set(loop, [...loops.get(loop) ?? [], node]);
    };
    return {
      before() {
        loops.clear();
        const path = { filename: context.filename, cwd: context.cwd };
        return isStoryFile(path) || isGeneratedFile(path, context.sourceCode.text) ? false : undefined;
      },
      AwaitExpression: add,
      ForOfStatement(node) {
        if (node.await) add(node);
      },
      "Program:exit"() {
        const reported = new Set<Awaiting>();
        const innerFirst = [...loops].toSorted(([left], [right]) => right.range[0] - left.range[0]);
        for (const [loop, awaits] of innerFirst) {
          const found = independentAwait(loop, awaits.filter((node) => !reported.has(node)), context.sourceCode);
          if (found === undefined) continue;
          for (const node of awaits) reported.add(node);
          context.report({ node: reportedNode(found, loop), messageId: "independent" });
        }
      },
    };
  },
});

/** The loops that repeat the `await`. A `for await` paces its own body, and a function starts anew. */
function loopsAround(node: Awaiting): readonly Loop[] {
  const loops: Loop[] = [];
  for (let child: Node = node, parent = parentOf(node); parent !== null && !isFunction(parent); child = parent, parent = parentOf(parent)) {
    if (!isLoop(parent) || !runsEveryTurn(parent, child)) continue;
    if (parent.type === "ForOfStatement" && parent.await) break;
    loops.push(parent);
  }
  return loops;
}

/** The `await` that waits, or the head of the loop when the `await` is part of an inner loop that needs its own turns. */
function reportedNode(found: Awaiting, loop: Loop): Node {
  if (loopsAround(found)[0] !== loop) return loop.type === "ForOfStatement" || loop.type === "ForInStatement" ? loop.right : loop.test ?? loop;
  return found.type === "AwaitExpression" ? found : found.right;
}

function independentAwait(loop: Loop, awaits: readonly Awaiting[], source: SourceCode): Awaiting | undefined {
  const walk = walkOf(loop, source);
  if (walk === null || isSharedByWorkers(walk, loop, source)) return undefined;
  const flow = traceLoop(loop, walk.heads, source);
  if (walk.takesFrom !== "counter" && walk.source !== null && flow.isWrittenInBody(walk.source) || flow.stopsEarly() ||
    testsOf(loop).some((test) => flow.waitsForState(test))) return undefined;
  const repeated = awaits.filter((node) => !flow.runsOnce(node));
  if (repeated.some((node) => flow.needsEarlierTurn(node) || usesTransaction(operandOf(node), loop, source) ||
    pacesEveryLoop(node, flow) || loopsAround(node)[0] === loop && setsThePace(node, flow, source))) return undefined;
  return repeated.find((node) => flow.readsTurn(operandOf(node)) && !isWorkOfItem(node, walk, source) &&
    (node.type === "ForOfStatement" || startsWork(operandOf(node), loop, source)));
}

/** How the loop walks a list, or null when it waits, polls or takes the list in chunks. */
function walkOf(loop: Loop, source: SourceCode): Walk | null {
  if (loop.type === "ForOfStatement" || loop.type === "ForInStatement") {
    if (CHUNK.test(source.getText(loop.left)) || CHUNK_LIST.test(source.getText(loop.right)) ||
      loop.right.type === "CallExpression" && CHUNKING_CALL.test(calleeName(loop.right) ?? "") || isReversed(loop.right, source)) return null;
    return { heads: writtenPlaces(loop.left, source), source: variableOf(loop.right, source), takesFrom: "list" };
  }
  for (const test of testsOf(loop)) {
    const queue = queueOf(test, source);
    if (queue !== null) return { heads: new Set([queue]), source: queue, takesFrom: "queue" };
    const counter = counterOf(test, loop, source);
    if (counter !== null) return { heads: new Set([counter]), source: counter, takesFrom: "counter" };
  }
  return null;
}

/** A list walked backwards undoes earlier steps, newest first. */
function isReversed(list: Node, source: SourceCode): boolean {
  const value = unwrapExpression(list);
  if (value.type === "CallExpression") return REVERSAL.test(calleeName(value) ?? "");
  const definition = variableOf(value, source)?.defs[0]?.node;
  return definition?.type === "VariableDeclarator" && definition.init?.type === "CallExpression" && isReversed(definition.init, source);
}

/** The parts of the loop's own test that must all hold. */
function testsOf(loop: Loop): readonly Node[] {
  const parts = (test: Node): readonly Node[] => test.type === "LogicalExpression"
    ? [...parts(test.left), ...parts(test.right)] : [test];
  return "test" in loop && loop.test !== null ? parts(loop.test) : [];
}

/** The list in `queue.length`, `queue.length > 0` and `queue.size !== 0`. */
function queueOf(test: Node, source: SourceCode): TsVariable | null {
  const size = test.type === "BinaryExpression" && staticValue(test.right)?.value === 0 ? unwrapExpression(test.left) : test;
  if (size.type !== "MemberExpression" || !/^(?:length|size)$/u.test(getPropertyName(size) ?? "")) return null;
  return variableOf(size.object, source);
}

/** The variable that the test compares and that every turn moves by one. */
function counterOf(test: Node, loop: Loop, source: SourceCode): TsVariable | null {
  if (test.type !== "BinaryExpression") return null;
  const repeats = (node: Node): boolean => node.range[0] >= loop.range[0] && node.range[1] <= loop.range[1] &&
    !(loop.type === "ForStatement" && loop.init !== null && node.range[1] <= loop.init.range[1]);
  for (const side of [test.left, test.right]) {
    const variable = variableOf(side, source);
    if (variable?.references.some(({ identifier }) => repeats(identifier) && movesByOne(parentOf(identifier))) === true) return variable;
  }
  return null;
}

function movesByOne(write: Node | null): boolean {
  if (write?.type === "UpdateExpression") return true;
  if (write?.type !== "AssignmentExpression") return false;
  const { left, operator, right } = write;
  if (operator !== "=") return /^[+-]=$/u.test(operator) && staticValue(right)?.value === 1;
  return right.type === "BinaryExpression" && /^[+-]$/u.test(right.operator) && staticValue(right.right)?.value === 1 &&
    left.type === "Identifier" && right.left.type === "Identifier" && left.name === right.left.name;
}

/** A counter, queue or iterator from outside the function hands each item to one of several workers. */
function isSharedByWorkers({ source: variable, takesFrom }: Walk, loop: Loop, source: SourceCode): boolean {
  if (variable === null) return false;
  const definition = variable.defs[0];
  const isOutside = variable.scope.variableScope !== source.getScope(loop).variableScope;
  if (takesFrom !== "list") return isOutside || definition?.type === "Parameter";
  if (definition === undefined) return false;
  if (ITERATOR_TYPE.test(source.getText(definition.name))) return true;
  const made = definition.node.type === "VariableDeclarator" && definition.node.init !== null ? unwrapExpression(definition.node.init) : null;
  return isOutside && made?.type === "CallExpression" &&
    (ITERATOR_METHODS.has(calleeName(made) ?? "") || source.getText(made.callee).endsWith("[Symbol.iterator]"));
}

/** Whether the `await` holds the loop back on purpose, runs a step of an ordered list, or already runs several calls together. */
function setsThePace(node: Awaiting, flow: LoopFlow, source: SourceCode): boolean {
  const operand = operandOf(node);
  if (parentOf(node)?.type === "ExpressionStatement" && !flow.readsTurn(operand)) return true;
  if (operand.type === "NewExpression") return operand.arguments.some((argument) => isFunction(argument) && /\bsetTimeout\b/u.test(source.getText(argument)));
  if (operand.type !== "CallExpression") return false;
  const name = calleeName(operand) ?? "";
  return PAUSE.test(name) || FAN_OUT.test(name) ||
    operand.callee.type === "MemberExpression" && ORDERED_WRITE.test(name) ||
    isStep(operand, flow) ||
    operand.arguments.some((argument) => argument.type === "Identifier" && CHUNK.test(argument.name) && flow.readsTurn(argument)) ||
    isPromiseGroup(operand) && operand.arguments[0]?.type !== "ArrayExpression";
}

/** An ordered write or a gate such as `limiter.take()` on an object that all turns share holds back the outer loops too. */
function pacesEveryLoop(node: Awaiting, flow: LoopFlow): boolean {
  const operand = operandOf(node);
  if (operand.type !== "CallExpression") return false;
  const name = calleeName(operand) ?? "";
  const [target] = operand.arguments;
  if (name === "appendFile") return target !== undefined && !flow.readsTurn(target);
  return operand.callee.type === "MemberExpression" && !flow.readsTurn(operand.callee.object) &&
    (ORDERED_WRITE.test(name) || parentOf(node)?.type === "ExpressionStatement" && !flow.readsTurn(operand));
}

/** `await task.warmup()`: the item does its own work and is given nothing, as a step of a sequence is. */
function isWorkOfItem(node: Awaiting, { heads }: Walk, source: SourceCode): boolean {
  const call = operandOf(node);
  if (call.type !== "CallExpression" || call.arguments.length > 0) return false;
  const callee = unwrapExpression(call.callee);
  const item = callee.type === "MemberExpression" ? variableOf(callee.object, source) : null;
  return item !== null && heads.has(item);
}

/** Whether the turn starts what it waits for. A promise that comes with the item already runs. */
function startsWork(value: Node, loop: Loop, source: SourceCode, seen = new Set<TsVariable>()): boolean {
  const node = unwrapExpression(value);
  if (node.type === "MemberExpression") return startsWork(node.object, loop, source, seen);
  if (node.type !== "Identifier") return node.type !== "ThisExpression";
  const variable = variableOf(node, source);
  if (variable === null || seen.has(variable)) return false;
  seen.add(variable);
  return variable.references.some(({ identifier, writeExpr }) => writeExpr != null &&
    identifier.range[0] >= loop.body.range[0] && identifier.range[1] <= loop.body.range[1] &&
    startsWork(writeExpr, loop, source, seen));
}

/** `await step()` and `await step.run()`: the items are the steps of a sequence. */
function isStep({ callee }: ESTree.CallExpression, flow: LoopFlow): boolean {
  if (callee.type === "Identifier") return flow.readsTurn(callee);
  return callee.type === "MemberExpression" && callee.object.type === "Identifier" && flow.readsTurn(callee.object) &&
    STEP_METHOD.test(getPropertyName(callee) ?? "");
}

/** Statements on one database transaction run one after another, so starting them together gains nothing. */
function usesTransaction(operand: Node, loop: Loop, source: SourceCode): boolean {
  const call = unwrapExpression(operand);
  if (call.type === "TaggedTemplateExpression") return isTransaction(call.tag, loop, source);
  if (call.type !== "CallExpression") return false;
  const callee = unwrapExpression(call.callee);
  const receiver = callee.type === "MemberExpression" ? callee.object : null;
  if (callee.type === "MemberExpression" && receiver?.type === "ThisExpression" && methodUsesTransaction(callee.property, source)) return true;
  const options = call.arguments.flatMap<Node>((argument) => argument.type === "ObjectExpression"
    ? argument.properties.map((property) => property.type === "Property" ? property.value : property.argument) : [argument]);
  return [receiver, ...options].some((node) => node !== null && isTransaction(node, loop, source)) ||
    receiver !== null && usesTransaction(receiver, loop, source);
}

function isTransaction(node: Node, loop: Loop, source: SourceCode, seen = new Set<TsVariable>()): boolean {
  const value = unwrapExpression(node);
  if (value.type === "MemberExpression") {
    const { object, property } = value;
    if (property.type !== "Identifier" && property.type !== "PrivateIdentifier") return false;
    return TRANSACTION_NAME.test(property.name) || isTransaction(object, loop, source, seen) ||
      object.type === "ThisExpression" && TRANSACTION_TYPE.test(fieldTypeOf(property, source));
  }
  const variable = variableOf(value, source);
  const definition = variable?.defs[0];
  if (variable === null || definition === undefined || seen.has(variable) || definition.name.range[0] >= loop.range[0] && definition.name.range[1] <= loop.range[1]) return false;
  seen.add(variable);
  if (TRANSACTION_NAME.test(variable.name) || TRANSACTION_TYPE.test(typeOfVariable(definition.name, source)) ||
    variable.references.some(({ identifier }) => identifier.range[0] < loop.range[0] && beginsTransaction(identifier)) ||
    definition.node.type === "VariableDeclarator" && definition.node.init?.type === "NewExpression" &&
      definition.node.init.arguments.some((argument) => isTransaction(argument, loop, source, seen))) return true;
  const callback = definition.type === "Parameter" ? parentOf(definition.node) : null;
  return callback?.type === "CallExpression" && opensTransaction(callback);
}

/** `db.transaction(callback)` and `db.transaction().execute(callback)`. */
function opensTransaction(call: ESTree.CallExpression): boolean {
  if (/transaction$/iu.test(calleeName(call) ?? "")) return true;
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
function methodUsesTransaction(name: Node, source: SourceCode): boolean {
  const method = classBodyOf(name)?.body.find((member) => member.type === "MethodDefinition" && source.getText(member.key) === source.getText(name));
  const uses = (node: Node): boolean => node.type === "MemberExpression" && node.object.type === "ThisExpression" &&
    (node.property.type === "Identifier" || node.property.type === "PrivateIdentifier") && TRANSACTION_TYPE.test(fieldTypeOf(node.property, source)) ||
    forEachAstChild(node, source.visitorKeys, uses);
  return method !== undefined && uses(method);
}

function classBodyOf(node: Node): ESTree.ClassBody | null {
  let owner: Node | null = node;
  while (owner !== null && owner.type !== "ClassBody") owner = parentOf(owner);
  return owner;
}

/** The written type of a field, declared in the class body or as a constructor parameter. */
function fieldTypeOf(field: ESTree.IdentifierName | ESTree.PrivateIdentifier, source: SourceCode): string {
  for (const member of classBodyOf(field)?.body ?? []) {
    if (member.type === "PropertyDefinition" && "name" in member.key && member.key.name === field.name) {
      return typeTextOf(member, source);
    }
    if (member.type !== "MethodDefinition" || member.kind !== "constructor") continue;
    for (const parameter of member.value.params) {
      if (parameter.type === "TSParameterProperty" && parameter.parameter.type === "Identifier" && parameter.parameter.name === field.name) {
        return typeTextOf(parameter.parameter, source);
      }
    }
  }
  return "";
}

/** The written type of a variable, also of `client` in `({ client }: { client: PoolClient })`. */
function typeOfVariable(name: Node, source: SourceCode): string {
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

function isPromiseGroup({ callee }: ESTree.CallExpression): boolean {
  return callee.type === "MemberExpression" && callee.object.type === "Identifier" && callee.object.name === "Promise";
}

function calleeName(call: ESTree.CallExpression): string | null {
  const callee = unwrapExpression(call.callee);
  if (callee.type === "Identifier") return callee.name;
  return callee.type === "MemberExpression" ? getPropertyName(callee) : null;
}

function operandOf(node: Awaiting): Node {
  const operand = unwrapExpression(node.type === "AwaitExpression" ? node.argument : node.right);
  return operand.type === "ChainExpression" ? operand.expression : operand;
}

function variableOf(node: Node, source: SourceCode): TsVariable | null {
  const value = unwrapExpression(node);
  return value.type === "Identifier" ? findVariable(source.getScope(value), value.name) : null;
}
