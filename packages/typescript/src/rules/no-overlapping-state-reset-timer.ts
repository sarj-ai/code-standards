/** @fileoverview no-overlapping-state-reset-timer — detect overlapping discarded timers resetting React state or DOM class membership. */

import { defineRule, type ESTree, type Identifier, type Node, type Scope, type SourceCode, type TsVariable } from "../types.js";
import { directArgumentCall, outerExpression, parentOf, unconditionallyTerminates, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { importsReactValue, reactHook } from "../utils/react-prop-bindings.js";
import { stateForSetter } from "../utils/state-for-setter.js";
import { enclosingFunction, isConstDeclaration, stableConstInitializer, stableFunctionDeclaration, stableValueBinding } from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName, staticValue } from "../utils/static-string.js";

const NAME = "no-overlapping-state-reset-timer";
const GLOBAL_RECEIVERS: ReadonlySet<string> = new Set(["window", "globalThis", "self"]);
const EFFECT_HOOKS = ["useEffect", "useLayoutEffect", "useInsertionEffect"] as const;

function isGlobal(source: SourceCode, identifier: Identifier): boolean {
  const variable = findVariable(source.getScope(identifier), identifier.name);
  return variable === null || variable.defs.length === 0;
}

function isDiscardedTimeout(source: SourceCode, node: ESTree.CallExpression): boolean {
  if (parentOf(outerExpression(node))?.type !== "ExpressionStatement" || node.optional) return false;
  const callee = unwrapExpression(node.callee);
  if (callee.type === "Identifier") return callee.name === "setTimeout" && isGlobal(source, callee);
  if (callee.type !== "MemberExpression" || callee.optional || getPropertyName(callee) !== "setTimeout") return false;
  const receiver = unwrapExpression(callee.object);
  return receiver.type === "Identifier" && GLOBAL_RECEIVERS.has(receiver.name) && isGlobal(source, receiver);
}

function callbackCall(argument: Node): { call: ESTree.CallExpression; guard: Node | null } | null {
  const callback = unwrapExpression(argument);
  if (callback.type !== "ArrowFunctionExpression" && callback.type !== "FunctionExpression") return null;
  const body = callback.body;
  if (body === null || (callback.type === "FunctionExpression" && callback.generator)) return null;
  const [statement] = body.type === "BlockStatement" ? body.body : [];
  const conditional = body.type === "BlockStatement" && body.body.length === 1 &&
    statement?.type === "IfStatement" && statement.alternate === null ? statement : null;
  const expression = conditional !== null ? soleExpression(conditional.consequent) :
    body.type === "BlockStatement" ? soleExpression(body) : body;
  if (expression === null) return null;
  const call = unwrapExpression(expression);
  return call.type === "CallExpression" && !call.optional ? { call, guard: conditional?.test ?? null } : null;
}

function soleExpression(node: Node): Node | null {
  if (node.type === "ExpressionStatement") return node.expression;
  if (node.type !== "BlockStatement") return null;
  const [statement] = node.body;
  return node.body.length === 1 && statement?.type === "ExpressionStatement" ? statement.expression : null;
}

function soleArgument(call: ESTree.CallExpression): Node | null {
  const [argument] = call.arguments;
  return call.arguments.length !== 1 || argument === undefined || argument.type === "SpreadElement" ? null : argument;
}

function constantArgument(source: SourceCode, call: ESTree.CallExpression): { readonly value: unknown } | null {
  const argument = soleArgument(call);
  return argument === null ? null : constantValue(source, argument);
}

function constantValue(source: SourceCode, argument: Node): { readonly value: unknown } | null {
  const direct = unwrapExpression(argument);
  if (direct.type === "Identifier" && direct.name === "undefined" && isGlobal(source, direct)) return { value: undefined };
  const named = direct.type === "Identifier" ? stableConstInitializer(source, direct) : null;
  const value = named === null ? direct : unwrapExpression(named.value);
  if ((value.type === "Literal" && !("regex" in value)) || (value.type === "TemplateLiteral" && value.expressions.length === 0)) {
    return staticValue(value);
  }
  return null;
}

function insideEffect(source: SourceCode, node: Node): boolean {
  for (let owner = enclosingFunction(node); owner !== null; owner = enclosingFunction(owner)) {
    const call = directArgumentCall(owner);
    if (call !== null && call.arguments[0] === outerExpression(owner) && EFFECT_HOOKS.some((hook) => reactHook(source, call.callee, hook))) return true;
  }
  return false;
}

function earlierDifferentUpdate(source: SourceCode, timer: ESTree.CallExpression, setter: TsVariable, reset: unknown): boolean {
  const owner = enclosingFunction(timer);
  if (owner === null) return false;
  return setter.references.some(({ identifier }) => {
    const callee = outerExpression(identifier);
    const call = parentOf(callee);
    if (call?.type !== "CallExpression" || call.callee !== callee || call.optional || call.range[1] > timer.range[0] ||
      enclosingFunction(call) !== owner) return false;
    const argument = soleArgument(call);
    if (argument === null) return false;
    const initial = constantValue(source, argument);
    if (initial !== null) return !Object.is(initial.value, reset);
    return dynamicValueDiffers(source, argument, reset) && waits(source, timer) && continuesTo(call, timer);
  });
}

/** Whether a value read at run time has an outcome other than the reset. An updater or a possible boolean is unknown. */
function dynamicValueDiffers(source: SourceCode, argument: Node, reset: unknown): boolean {
  const constant = constantValue(source, argument);
  if (constant !== null) return !Object.is(constant.value, reset);
  const value = unwrapExpression(argument);
  switch (value.type) {
    case "ArrowFunctionExpression":
    case "FunctionExpression":
      return false;
    case "ArrayExpression":
    case "ObjectExpression":
    case "TemplateLiteral":
      return true;
    case "ConditionalExpression":
      return dynamicValueDiffers(source, value.consequent, reset) || dynamicValueDiffers(source, value.alternate, reset);
    case "Identifier": {
      const initializer = stableConstInitializer(source, value);
      if (initializer !== null) return dynamicValueDiffers(source, initializer.value, reset);
      // An import can hold the reset value or an updater, which this file does not show. A function name is an updater.
      const binding = findVariable(source.getScope(value), value.name);
      return typeof reset !== "boolean" && binding !== null &&
        !binding.defs.some(({ type }) => type === "ImportBinding" || type === "FunctionName");
    }
    default:
      return typeof reset !== "boolean";
  }
}

/** A timer without a delay ends before another press can start. */
function waits(source: SourceCode, timer: ESTree.CallExpression): boolean {
  const delay = timer.arguments[1];
  return delay !== undefined && constantValue(source, delay)?.value !== 0;
}

/** Whether control can pass from an update to a later timer: no exit in between and no separate branches. */
function continuesTo(update: Node, timer: Node): boolean {
  let child = update;
  for (let parent = parentOf(child); parent !== null; child = parent, parent = parentOf(parent)) {
    const statements: readonly Node[] = parent.type === "BlockStatement" ? parent.body : parent.type === "SwitchCase" ? parent.consequent : [];
    const shared = contains(parent, timer);
    if (shared || statements.slice(statements.indexOf(child) + 1).some(unconditionallyTerminates)) return shared && statements.length > 0;
  }
  return false;
}

/** What a read holds while the timer is pending: one known value, or any value but the reset. */
type Held = { readonly known: true; readonly value: unknown } | { readonly known: false; readonly reset: unknown };
type HeldRead = (expression: Node) => Held | null;

interface Condition {
  readonly test: Node;
  readonly runsWhen: boolean;
}

/** Whether a second run cannot start while the timer is pending. */
function runsOnce(source: SourceCode, timer: Node, setter: TsVariable, { state, owner: component }: NonNullable<ReturnType<typeof stateForSetter>>, reset: unknown): boolean {
  const handler = enclosingFunction(timer);
  if (handler !== null && guarded(source, timer, handler, (expression) => refLock(source, expression, handler, timer))) return true;
  return setsBeforeWaiting(source, setter, timer, reset) && heldValues(source, setter, reset).every((held) =>
    guarded(source, timer, component, (expression) => expression.type === "Identifier" && findVariable(source.getScope(expression), expression.name) === state ? held : null));
}

/** Whether an update to another value runs at once in the handler, on the way to the timer. Without one, a second press during the wait still passes the guard. */
function setsBeforeWaiting(source: SourceCode, setter: TsVariable, timer: Node, reset: unknown): boolean {
  return setter.references.some(({ identifier }) => {
    const callee = outerExpression(identifier);
    const call = parentOf(callee);
    if (call?.type !== "CallExpression" || call.callee !== callee || !precedes(call, timer)) return false;
    const argument = soleArgument(call);
    return argument !== null && dynamicValueDiffers(source, argument, reset) && runsAtOnce(source, call);
  });
}

/** Whether a node's statement comes before the timer in a block around it. */
function precedes(node: Node, timer: Node): boolean {
  const statement = parentOf(outerExpression(node));
  const block = statement === null ? null : parentOf(statement);
  return statement?.type === "ExpressionStatement" && block !== null && contains(block, timer) && node.range[1] <= timer.range[0];
}

/** Whether a node runs before any await of its handler and outside a promise or timer callback. */
function runsAtOnce(source: SourceCode, node: Node): boolean {
  for (let owner = enclosingFunction(node); owner !== null; owner = enclosingFunction(owner)) {
    if (/\bawait\b/v.test(source.text.slice(owner.range[0], node.range[1]))) return false;
    const host = directArgumentCall(owner);
    if (host === null) return true;
    if (/\b(?:then|catch|finally|setTimeout)$/v.test(source.getText(host.callee))) return false;
  }
  return true;
}

/** Every value other than the reset that this file gives the state. */
function heldValues(source: SourceCode, setter: TsVariable, reset: unknown): readonly Held[] {
  return setter.references.filter((reference) => reference.init !== true).flatMap(({ identifier }): readonly Held[] => {
    const callee = outerExpression(identifier);
    const call = parentOf(callee);
    const constant = call?.type === "CallExpression" && call.callee === callee ? constantArgument(source, call) : null;
    if (constant === null) return [{ known: false, reset }];
    return Object.is(constant.value, reset) ? [] : [{ known: true, value: constant.value }];
  });
}

/** `ref.current` when the handler sets it to true before any wait on the way to the timer, and releases it only from a timer. */
function refLock(source: SourceCode, expression: Node, handler: ESTree.Function | ESTree.ArrowFunctionExpression, timer: Node): Held | null {
  if (expression.type !== "MemberExpression" || getPropertyName(expression) !== "current" || expression.object.type !== "Identifier") return null;
  const writes = (findVariable(source.getScope(expression.object), expression.object.name)?.references ?? []).flatMap(({ identifier }) => {
    const target = parentOf(identifier);
    const write = target === null ? null : parentOf(target);
    return write?.type === "AssignmentExpression" && write.left === target && contains(handler, write) && !releasedByTimer(source, write, handler) ? [write] : [];
  });
  const locks = writes.some((write) => precedes(write, timer) && runsAtOnce(source, write));
  return locks && writes.every((write) => constantValue(source, write.right)?.value === true) ? { known: true, value: true } : null;
}

function releasedByTimer(source: SourceCode, write: Node, handler: Node): boolean {
  const owner = enclosingFunction(write);
  const host = owner === null || owner === handler ? null : directArgumentCall(owner);
  return host !== null && source.getText(host.callee).endsWith("setTimeout");
}

/** Whether a condition stops a node from running, up to `boundary`: around it, or at every use of the function around it. */
function guarded(source: SourceCode, node: Node, boundary: Node | null, read: HeldRead, seen: ReadonlySet<TsVariable> = new Set()): boolean {
  let child = node;
  for (let parent = parentOf(child); parent !== null && child !== boundary; child = parent, parent = parentOf(parent)) {
    if (conditionsOn(parent, child).some(({ test, runsWhen }) => truth(source, test, read) === !runsWhen) ||
      (parent.type === "SwitchStatement" && child.type === "SwitchCase" && skipsCase(source, parent, child, read))) return true;
    const handler = parent === boundary ? undefined : functionName(source, parent);
    if (handler === undefined || seen.has(handler)) continue;
    const uses = handler.references.filter((reference) => reference.init !== true);
    if (uses.length > 0 && uses.every(({ identifier }) => guarded(source, identifier, boundary, read, new Set([...seen, handler])))) return true;
  }
  return false;
}

/** The name of a function declaration or of a const that holds the function. */
function functionName(source: SourceCode, node: Node): TsVariable | undefined {
  if (node.type !== "FunctionDeclaration" && (node.type !== "VariableDeclarator" || !isConstDeclaration(parentOf(node)))) return undefined;
  return (source.getDeclaredVariables(node) as TsVariable[]).find((variable) => variable.defs.some(({ type }) => type !== "Parameter"));
}

/** The conditions that decide whether `child` runs or can be pressed inside its direct parent. */
function conditionsOn(parent: Node, child: Node): readonly Condition[] {
  switch (parent.type) {
    case "IfStatement":
    case "ConditionalExpression":
      return child === parent.test ? [] : [{ test: parent.test, runsWhen: child === parent.consequent }];
    case "LogicalExpression":
      return child === parent.right && parent.operator !== "??" ? [{ test: parent.left, runsWhen: parent.operator === "&&" }] : [];
    case "BlockStatement":
      return parent.body.flatMap((statement) => statement.range[1] <= child.range[0] && statement.type === "IfStatement" &&
        unconditionallyTerminates(statement.consequent) ? [{ test: statement.test, runsWhen: false }] : []);
    case "JSXOpeningElement":
      return parent.attributes.flatMap((attribute) => attribute.type === "JSXAttribute" && attribute.name.name === "disabled" &&
        attribute.value?.type === "JSXExpressionContainer" ? [{ test: attribute.value.expression, runsWhen: false }] : []);
    default:
      return [];
  }
}

/** Whether neither a case nor the cases that fall through to it match. */
function skipsCase(source: SourceCode, statement: ESTree.SwitchStatement, entry: ESTree.SwitchCase, read: HeldRead): boolean {
  const held = read(unwrapExpression(statement.discriminant));
  const before = statement.cases.slice(0, statement.cases.indexOf(entry));
  const start = before.findLastIndex(({ consequent }) => consequent.some(unconditionallyTerminates)) + 1;
  return held !== null && [...before.slice(start), entry].every(({ test }) => {
    const constant = test === null ? null : constantValue(source, test);
    return constant !== null && matches(held, constant.value, false) === false;
  });
}

/** What a test gives while the timer is pending, or null when that is not known. */
function truth(source: SourceCode, expression: Node, read: HeldRead): boolean | null {
  const node = unwrapExpression(expression);
  const constant = constantValue(source, node);
  if (constant !== null) return Boolean(constant.value);
  const held = read(node);
  // An unknown value counts as set when the reset is falsy: `if (copied) return` is how such a state is tested.
  if (held !== null) return held.known ? Boolean(held.value) : held.reset ? null : true;
  switch (node.type) {
    case "Identifier": {
      const initializer = stableConstInitializer(source, node);
      return initializer === null ? null : truth(source, initializer.value, read);
    }
    case "UnaryExpression": {
      const operand = node.operator === "!" ? truth(source, node.argument, read) : null;
      return operand === null ? null : !operand;
    }
    case "LogicalExpression":
      return node.operator === "??" ? null : combined([truth(source, node.left, read), truth(source, node.right, read)], node.operator === "||");
    case "BinaryExpression":
      return comparison(source, node, read);
    case "CallExpression": {
      const answer = node.arguments.length === 0 ? localAnswer(source, node.callee) : null;
      return answer === null ? null : truth(source, answer, read);
    }
    default:
      return null;
  }
}

/** The result of `||` or `&&`, where one side equal to `decides` settles it. */
function combined(sides: readonly (boolean | null)[], decides: boolean): boolean | null {
  if (sides.includes(decides)) return decides;
  return sides.includes(null) ? null : !decides;
}

function comparison(source: SourceCode, { left, operator, right }: Extract<Node, { type: "BinaryExpression" }>, read: HeldRead): boolean | null {
  if (!/^[!=]==?$/v.test(operator)) return null;
  const held = read(unwrapExpression(left)) ?? read(unwrapExpression(right));
  const constant = constantValue(source, left) ?? constantValue(source, right);
  const equal = held === null || constant === null ? null : matches(held, constant.value, operator.length === 2);
  return equal !== null && operator.startsWith("!") ? !equal : equal;
}

function matches(held: Held, value: unknown, loose: boolean): boolean | null {
  const same = (other: unknown): boolean => Object.is(other, value) || (loose && other == null && value == null);
  if (held.known) return same(held.value);
  return same(held.reset) ? false : null;
}

/** The only expression an earlier local function without parameters returns. */
function localAnswer(source: SourceCode, callee: Node): Node | null {
  const name = unwrapExpression(callee);
  if (name.type !== "Identifier") return null;
  const local = stableConstInitializer(source, name)?.value ?? stableFunctionDeclaration(source, name);
  if (local === null || (local.type !== "ArrowFunctionExpression" && local.type !== "FunctionExpression" && local.type !== "FunctionDeclaration") ||
    local.async || local.generator || local.range[1] > name.range[0] || local.body === null) return null;
  if (local.body.type !== "BlockStatement") return local.body;
  const [statement] = local.body.body;
  return local.body.body.length === 1 && statement?.type === "ReturnStatement" ? statement.argument : null;
}

function contains(node: Node, inner: Node): boolean {
  return node.range[0] <= inner.range[0] && inner.range[1] <= node.range[1];
}

function classMutation(source: SourceCode, call: ESTree.CallExpression, method: string): { element: Identifier; token: string } | null {
  const callee = unwrapExpression(call.callee);
  if (call.optional || callee.type !== "MemberExpression" || callee.optional || getPropertyName(callee) !== method) return null;
  const list = unwrapExpression(callee.object);
  if (list.type !== "MemberExpression" || list.optional || getPropertyName(list) !== "classList") return null;
  const element = unwrapExpression(list.object);
  const token = constantArgument(source, call)?.value;
  return element.type === "Identifier" && typeof token === "string" ? { element, token } : null;
}

function overlappingClassReset(source: SourceCode, timer: ESTree.CallExpression, reset: ESTree.CallExpression, guard: Node | null): boolean {
  const removal = classMutation(source, reset, "remove");
  if (removal === null) return false;
  const owner = enclosingFunction(timer);
  if (owner === null) return false;
  const statement = parentOf(outerExpression(timer));
  const block = statement === null ? null : parentOf(statement);
  if (statement?.type !== "ExpressionStatement" || block?.type !== "BlockStatement" || block !== owner.body) return false;
  const previous = block.body[block.body.indexOf(statement) - 1];
  if (previous?.type !== "ExpressionStatement") return false;
  const expression = unwrapExpression(previous.expression);
  if (expression.type !== "CallExpression") return false;
  const addition = classMutation(source, expression, "add");
  if (addition === null || addition.token !== removal.token || addition.element.name !== removal.element.name) return false;

  const lookup = stableConstInitializer(source, removal.element);
  const element = lookup?.variable ?? findVariable(source.getScope(removal.element), removal.element.name);
  if (element === null ||
    (lookup !== null && (enclosingFunction(lookup.declaration) !== owner || !isDocumentLookup(source, lookup.value, "getElementById"))) ||
    (guard !== null && !connectivityGuard(source, guard, element)) ||
    findVariable(source.getScope(addition.element), addition.element.name) !== element) return false;
  return !keepsFirstExpiry(source, block.body, previous, element, removal.token) &&
    !insideEffect(source, timer) && (lookup !== null || assignedDocumentElement(source, element, expression, owner));
}

function assignedDocumentElement(
  source: SourceCode,
  element: TsVariable,
  addition: ESTree.CallExpression,
  owner: ESTree.Function | ESTree.ArrowFunctionExpression,
): boolean {
  const declaration = element.defs[0]?.node;
  if (element.defs.length !== 1 || declaration?.type !== "VariableDeclarator" ||
    declaration.id.type !== "Identifier" || declaration.init === null || enclosingFunction(declaration) !== owner) return false;
  const parent = parentOf(declaration);
  const initial = unwrapExpression(declaration.init);
  if (parent?.type !== "VariableDeclaration" || parent.kind !== "let" ||
    initial.type !== "Literal" || initial.raw !== "null") return false;

  // The timer closes over this invocation's local. Each write must select an
  // existing element before the unconditional addition in this function body.
  let selected = false;
  for (const reference of element.references) {
    if (reference.init === true || !reference.isWrite()) continue;
    const target = outerExpression(reference.identifier);
    const assignment = parentOf(target);
    if (assignment?.type !== "AssignmentExpression" || assignment.operator !== "=" || assignment.left !== target ||
      assignment.range[0] < declaration.range[1] || assignment.range[1] >= addition.range[0] ||
      reference.from.variableScope.block !== owner ||
      (!isDocumentLookup(source, assignment.right, "getElementById") && !isDocumentQueryMatch(source, assignment.right))) return false;
    selected = true;
  }
  return selected && !hasLexicalEval(element.scope);
}

function hasLexicalEval(scope: Scope): boolean {
  if (scope.through.some(({ identifier }) => isDirectEval(identifier))) return true;
  // In a non-strict scope, a local binding named eval can also hold the intrinsic.
  const scopes = [scope];
  for (let current = scopes.pop(); current !== undefined; current = scopes.pop()) {
    if (current.isStrict) continue;
    if (current.set.get("eval")?.references.some(({ identifier }) => isDirectEval(identifier))) return true;
    for (const child of current.childScopes) scopes.push(child);
  }
  return false;
}

function isDirectEval(identifier: Identifier): boolean {
  if (identifier.name !== "eval") return false;
  const callee = outerExpression(identifier);
  const call = parentOf(callee);
  return call?.type === "CallExpression" && !call.optional && call.callee === callee;
}

function isDocumentQueryMatch(source: SourceCode, value: Node): boolean {
  const match = unwrapExpression(value);
  if (match.type !== "Identifier") return false;
  const binding = findVariable(source.getScope(match), match.name);
  const declaration = binding?.defs[0]?.node;
  if (binding === null || binding.defs.length !== 1 || declaration?.type !== "VariableDeclarator" ||
    declaration.id.type !== "Identifier") return false;
  const parent = parentOf(declaration);
  if (parent?.type !== "VariableDeclaration" || parent.kind !== "const") return false;
  const loop = parentOf(parent);
  if (loop?.type !== "ForOfStatement" || loop.left !== parent || loop.await || !stableValueBinding(binding)) return false;
  const iterable = unwrapExpression(loop.right);
  if (iterable.type !== "Identifier") return isDocumentLookup(source, iterable, "querySelectorAll");
  const selection = stableConstInitializer(source, iterable);
  return selection !== null && isDocumentLookup(source, selection.value, "querySelectorAll") &&
    selection.variable.references.every((reference) => !reference.isRead() || reference.identifier === iterable);
}

function isDocumentLookup(source: SourceCode, value: Node, method: "getElementById" | "querySelectorAll"): boolean {
  const initializer = unwrapExpression(value);
  if (initializer.type !== "CallExpression" || initializer.optional) return false;
  const lookup = unwrapExpression(initializer.callee);
  if (lookup.type !== "MemberExpression" || lookup.optional || getPropertyName(lookup) !== method) return false;
  const receiver = unwrapExpression(lookup.object);
  return receiver.type === "Identifier" && receiver.name === "document" && isGlobal(source, receiver);
}

function connectivityGuard(source: SourceCode, guard: Node, variable: TsVariable): boolean {
  const test = unwrapExpression(guard);
  if (test.type !== "MemberExpression" || test.optional || getPropertyName(test) !== "isConnected") return false;
  const object = unwrapExpression(test.object);
  return object.type === "Identifier" && findVariable(source.getScope(object), object.name) === variable;
}

function keepsFirstExpiry(source: SourceCode, statements: readonly Node[], addition: Node, variable: TsVariable, token: string): boolean {
  for (const statement of statements) {
    if (statement === addition) return false;
    if (statement.type !== "IfStatement" || statement.alternate !== null) continue;
    const branch = statement.consequent;
    const exit = branch.type === "BlockStatement" && branch.body.length === 1 ? branch.body[0] : branch;
    if (exit?.type !== "ReturnStatement") continue;
    const test = unwrapExpression(statement.test);
    if (test.type !== "CallExpression") continue;
    const check = classMutation(source, test, "contains");
    if (check !== null && check.token === token && findVariable(source.getScope(check.element), check.element.name) === variable) return true;
  }
  return false;
}

export default defineRule({
  meta: {
    type: "problem",
    docs: { description: "Avoid discarded timers that reset React state or DOM classes after a newer update.", url: docsUrl(NAME) },
    schema: [],
    messages: {
      noOverlappingStateResetTimer: "This discarded timeout can reset feedback after a newer invocation of the same handler, cutting it short. Cancel the previous timeout when scheduling a new one for the same state or element, or use effect cleanup with a distinct update token.",
    },
  },
  createOnce(context) {
    return {
      before() {
        const file = { filename: context.filename, cwd: context.cwd };
        const source = context.sourceCode;
        return !isTestFile(file) && !isGeneratedFile(file, source.text) &&
          (importsReactValue(source) || source.text.includes("classList"));
      },
      CallExpression(node) {
        const source = context.sourceCode;
        const [argument] = node.arguments;
        if (argument === undefined || !isDiscardedTimeout(source, node)) return;
        const callback = callbackCall(argument);
        if (callback === null) return;
        const { call: reset, guard } = callback;
        if (overlappingClassReset(source, node, reset, guard)) {
          context.report({ node, messageId: "noOverlappingStateResetTimer" });
          return;
        }
        if (guard !== null) return;
        const callee = unwrapExpression(reset.callee);
        if (callee.type !== "Identifier") return;
        const setter = findVariable(source.getScope(callee), callee.name);
        const binding = setter === null ? null : stateForSetter(source, setter);
        if (setter === null || binding === null) return;
        const declarator = setter.defs[0]?.node;
        if (declarator === undefined || !isConstDeclaration(parentOf(declarator))) return;
        const constant = constantArgument(source, reset);
        if (constant !== null && earlierDifferentUpdate(source, node, setter, constant.value) && !insideEffect(source, node) &&
          !runsOnce(source, node, setter, binding, constant.value)) {
          context.report({ node, messageId: "noOverlappingStateResetTimer" });
        }
      },
    };
  },
});
