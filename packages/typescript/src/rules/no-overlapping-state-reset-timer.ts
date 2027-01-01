/** @fileoverview no-overlapping-state-reset-timer — detect overlapping discarded timers resetting React state or DOM class membership. */

import { defineRule, tsVariable, type ESTree, type Identifier, type Node, type Scope, type SourceCode, type TsVariable } from "../types.js";
import { contains, directArgumentCall, forEachAstChild, isErasedExpression, isFunction, isWrittenOrDeleted, outerExpression, parentOf, unconditionallyTerminates, unwrapChain, unwrapExpression, variablesIn } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { importsReactValue, reactHook } from "../utils/react-prop-bindings.js";
import { stateForSetter } from "../utils/state-for-setter.js";
import { enclosingFunction, isConstDeclaration, stableConstInitializer, stableFunction, stableValueBinding } from "../utils/stable-value-binding.js";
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

function callOf(identifier: Node): ESTree.CallExpression | null {
  const callee = outerExpression(identifier);
  const call = parentOf(callee);
  return call?.type === "CallExpression" && call.callee === callee ? call : null;
}

interface StateSetter extends NonNullable<ReturnType<typeof stateForSetter>> {
  readonly setter: TsVariable;
}

function setterOf(source: SourceCode, call: ESTree.CallExpression): StateSetter | null {
  const callee = unwrapExpression(call.callee);
  const setter = callee.type === "Identifier" ? findVariable(source.getScope(callee), callee.name) : null;
  const binding = setter === null ? null : stateForSetter(source, setter);
  const declarator = setter?.defs[0]?.node;
  return setter !== null && binding !== null && declarator !== undefined && isConstDeclaration(parentOf(declarator)) ? { setter, ...binding } : null;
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
  readonly test: Node | null;
  readonly runsWhen: boolean;
  readonly emptyStringTruthy?: boolean;
}

function overlappingStateReset(source: SourceCode, timer: ESTree.CallExpression, reset: ESTree.CallExpression): boolean {
  const target = setterOf(source, reset);
  const constant = constantArgument(source, reset);
  return target !== null && constant !== null && earlierDifferentUpdate(source, timer, target.setter, constant.value) &&
    !insideEffect(source, timer) && !runsOnce(source, timer, target, constant.value);
}

function earlierDifferentUpdate(source: SourceCode, timer: ESTree.CallExpression, setter: TsVariable, reset: unknown): boolean {
  const owner = enclosingFunction(timer);
  if (owner === null) return false;
  return setter.references.some(({ identifier }) => {
    const call = callOf(identifier);
    if (call === null || call.optional || call.range[1] > timer.range[0] ||
      enclosingFunction(call) !== owner) return false;
    const argument = soleArgument(call);
    if (argument === null) return false;
    const initial = constantValue(source, argument);
    if (initial !== null) return !Object.is(initial.value, reset);
    return dynamicValueDiffers(source, argument, reset) && waits(source, timer) && continuesTo(call, timer);
  });
}

/** Whether a second run cannot start while the timer is pending. */
function runsOnce(source: SourceCode, timer: Node, { setter, state, owner: component }: StateSetter, reset: unknown): boolean {
  const handler = enclosingFunction(timer);
  if (handler !== null && guarded(source, timer, handler, (expression) => refLock(source, expression, handler, timer))) return true;
  return setsBeforeWaiting(source, setter, timer, reset) && heldValues(source, setter, reset).every((held) =>
    guarded(source, timer, component, (expression) => expression.type === "Identifier" && findVariable(source.getScope(expression), expression.name) === state ? held : null));
}

/** Whether an update to another value runs at once in the handler, on the way to the timer. Without one, a second press during the wait still passes the guard. */
function setsBeforeWaiting(source: SourceCode, setter: TsVariable, timer: Node, reset: unknown): boolean {
  return setter.references.some(({ identifier }) => {
    const call = callOf(identifier);
    if (call === null || !precedes(call, timer)) return false;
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
    const call = callOf(identifier);
    const constant = call === null ? null : constantArgument(source, call);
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

interface JsxContext {
  control: ESTree.JSXOpeningElement | null;
  eventName: string | null;
  inTrigger: boolean;
}

function updateJsxContext(ctx: JsxContext, parent: Node, child: Node): void {
  if (parent.type === "JSXAttribute" && parent.name.type === "JSXIdentifier" && ctx.eventName === null) {
    ctx.eventName = parent.name.name;
  }
  if (parent.type === "JSXOpeningElement" && ctx.control === null) {
    ctx.control = parent;
  }
  if (child.type === "JSXElement" && isTriggerElement(child.openingElement)) {
    ctx.inTrigger = true;
  }
}

/** Whether a condition stops a node from running, up to `boundary`: around it, or at every use of the function around it. */
function guarded(source: SourceCode, node: Node, boundary: Node | null, read: HeldRead, seen: ReadonlySet<TsVariable> = new Set()): boolean {
  let child = node;
  const ctx: JsxContext = { control: null, eventName: null, inTrigger: false };
  for (let parent = parentOf(child); parent !== null && child !== boundary; child = parent, parent = parentOf(parent)) {
    updateJsxContext(ctx, parent, child);
    if (blocks(source, parent, child, read, ctx)) return true;
    const handler = parent === boundary ? undefined : functionName(source, parent);
    if (handler === undefined || seen.has(handler)) continue;
    const uses = handler.references.filter((reference) => reference.init !== true);
    if (uses.length > 0 && uses.every(({ identifier }) => guarded(source, identifier, boundary, read, new Set([...seen, handler])))) return true;
  }
  return false;
}

function blocks(
  source: SourceCode,
  parent: Node,
  child: Node,
  read: HeldRead,
  ctx: JsxContext,
): boolean {
  return conditionsOn(parent, child, ctx).some(({ test, runsWhen, emptyStringTruthy }) =>
    (test === null ? true : truth(source, test, read, { emptyStringTruthy: emptyStringTruthy === true })) === !runsWhen) ||
    (parent.type === "SwitchStatement" && child.type === "SwitchCase" && skipsCase(source, parent, child, read));
}

/** The name of a function declaration or of a const that holds the function. */
function functionName(source: SourceCode, node: Node): TsVariable | undefined {
  if (node.type !== "FunctionDeclaration" && (node.type !== "VariableDeclarator" || !isConstDeclaration(parentOf(node)))) return undefined;
  return source.getDeclaredVariables(node).map(tsVariable).find((variable) => variable.defs.some(({ type }) => type !== "Parameter"));
}

const NATIVE_FORM_CONTROLS: ReadonlySet<string> = new Set(["input", "textarea", "select", "button"]);
const NATIVE_DISABLEABLE: ReadonlySet<string> = new Set(["input", "textarea", "select", "button", "fieldset", "optgroup", "option"]);
const NON_TEXT_INPUT_TYPES: ReadonlySet<string> = new Set(["checkbox", "radio", "button", "submit", "reset", "image", "range", "color", "file", "hidden"]);
const EDITING_EVENTS: ReadonlySet<string> = new Set(["onChange", "onInput", "onBeforeInput", "onPaste", "onValueChange"]);
const OPEN_PROPS: ReadonlySet<string> = new Set(["open", "isOpen", "show", "visible"]);
const OVERLAY_ELEMENT = /(?:Dialog|Sheet|Modal|Drawer|Overlay)$/iu;
const TRIGGER_ELEMENT = /(?:Trigger|^summary)$/iu;
const CUSTOM_TEXT_INPUT = /(?:input|field|textarea|pin|otp|code|editor|search|textbox)/iv;
const NON_TEXT_CUSTOM = /(?:button|link|checkbox|radio|switch|toggle)$/iv;
const CUSTOM_FORM_CONTROL = /(?:input|field|textarea|pin|otp|code|editor|search|textbox|select|button|submit|picker|control)/iv;

function jsxTagName(element: ESTree.JSXOpeningElement): string | null {
  const { name } = element;
  switch (name.type) {
    case "JSXIdentifier": return name.name;
    case "JSXMemberExpression": return name.property.name;
    case "JSXNamespacedName": return null;
    default: return assertNever(name);
  }
}

function isNativeTag(element: ESTree.JSXOpeningElement): boolean {
  return element.name.type === "JSXIdentifier" && /^[a-z]/v.test(element.name.name);
}

function isTriggerElement(element: ESTree.JSXOpeningElement): boolean {
  const tag = jsxTagName(element);
  return tag !== null && TRIGGER_ELEMENT.test(tag);
}

// The conditions that decide whether `child` runs or can be pressed inside its direct parent.
function conditionsOn(
  parent: Node,
  child: Node,
  { control, eventName, inTrigger }: JsxContext,
): readonly Condition[] {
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
      return elementLocks(parent, eventName);
    case "JSXElement": {
      const element = parent.openingElement;
      if (child === element) return [];
      const results: Condition[] = [...locks(element, ["inert", "hidden"])];
      if (!inTrigger) results.push(...openGate(element));
      const isFieldset = element.name.type === "JSXIdentifier" && element.name.name === "fieldset";
      const inLegend = child.type === "JSXElement" && jsxTagName(child.openingElement) === "legend";
      if (isFieldset && !inLegend && supportsFieldsetDisabled(control)) {
        results.push(...locks(element, ["disabled"]));
      }
      return results;
    }
    default:
      return [];
  }
}

function supportsFieldsetDisabled(control: ESTree.JSXOpeningElement | null): boolean {
  if (control === null) return false;
  if (!isNativeTag(control)) return true;
  const tag = jsxTagName(control);
  return tag !== null && NATIVE_FORM_CONTROLS.has(tag);
}

function elementLocks(element: ESTree.JSXOpeningElement, eventName: string | null): readonly Condition[] {
  const names = ["inert", "hidden"];
  const tag = jsxTagName(element);
  const editing = eventName !== null && EDITING_EVENTS.has(eventName);
  if (isNativeTag(element)) {
    if (tag !== null && NATIVE_DISABLEABLE.has(tag)) names.push("disabled");
    if (editing && supportsReadOnly(element)) names.push("readOnly");
  } else {
    names.push("disabled", "isDisabled");
    if (tag !== null && CUSTOM_FORM_CONTROL.test(tag)) names.push("locked");
    if (editing && supportsReadOnly(element)) names.push("readOnly", "isReadOnly");
  }
  return locks(element, names);
}

function supportsReadOnly(element: ESTree.JSXOpeningElement): boolean {
  const tag = jsxTagName(element);
  if (tag === null) return false;
  if (isNativeTag(element)) {
    return tag === "textarea" || (tag === "input" && !NON_TEXT_INPUT_TYPES.has(inputType(element) ?? "text"));
  }
  return CUSTOM_TEXT_INPUT.test(tag) && !NON_TEXT_CUSTOM.test(tag);
}

function inputType(element: ESTree.JSXOpeningElement): string | null {
  for (const attribute of element.attributes) {
    if (attribute.type !== "JSXAttribute" || attribute.name.type !== "JSXIdentifier" || attribute.name.name !== "type") continue;
    if (attribute.value?.type === "Literal" && typeof attribute.value.value === "string") return attribute.value.value.toLowerCase();
    if (attribute.value?.type === "JSXExpressionContainer") {
      const value = staticValue(attribute.value.expression);
      return typeof value?.value === "string" ? value.value.toLowerCase() : null;
    }
  }
  return null;
}

function openGate(element: ESTree.JSXOpeningElement): readonly Condition[] {
  if (!isOverlayElement(element)) return [];
  return element.attributes.flatMap((attribute) =>
    attribute.type === "JSXAttribute" && attribute.name.type === "JSXIdentifier" &&
    OPEN_PROPS.has(attribute.name.name) && attribute.value?.type === "JSXExpressionContainer"
      ? [{ test: attribute.value.expression, runsWhen: true }] : []);
}

function isOverlayElement(element: ESTree.JSXOpeningElement): boolean {
  const { name } = element;
  switch (name.type) {
    case "JSXIdentifier": return OVERLAY_ELEMENT.test(name.name);
    case "JSXMemberExpression": {
      const base = name.object.type === "JSXIdentifier" ? name.object.name : null;
      return OVERLAY_ELEMENT.test(name.property.name) || (base !== null && OVERLAY_ELEMENT.test(base));
    }
    case "JSXNamespacedName": return false;
    default: return assertNever(name);
  }
}

function assertNever(value: never): never {
  throw new Error(`Unexpected node: ${String(value)}`);
}

function locks(element: ESTree.JSXOpeningElement, names: readonly string[]): readonly Condition[] {
  const nameSet = new Set(names);
  return element.attributes.flatMap((attribute): readonly Condition[] => {
    if (attribute.type !== "JSXAttribute" || attribute.name.type !== "JSXIdentifier" || !nameSet.has(attribute.name.name)) return [];
    const emptyStringTruthy = attribute.name.name === "inert";
    if (attribute.value === null || (emptyStringTruthy && attribute.value.type === "Literal" && attribute.value.value === "")) {
      return [{ test: null, runsWhen: false }];
    }
    return attribute.value.type === "JSXExpressionContainer"
      ? [{ test: attribute.value.expression, runsWhen: false, emptyStringTruthy }] : [];
  });
}

/** Whether neither a case nor the cases that fall through to it match. */
function skipsCase(source: SourceCode, statement: ESTree.SwitchStatement, entry: ESTree.SwitchCase, read: HeldRead): boolean {
  const held = read(unwrapExpression(statement.discriminant));
  if (held === null) return false;
  const entryIndex = statement.cases.indexOf(entry);
  if (entry.test === null) {
    return statement.cases.some((other, index) => {
      if (other === entry || other.test === null) return false;
      const constant = constantValue(source, other.test);
      if (constant === null || matches(held, constant.value, false) !== true) return false;
      return index > entryIndex ||
        statement.cases.slice(index, entryIndex).some(({ consequent }) => consequent.some(unconditionallyTerminates));
    });
  }
  const before = statement.cases.slice(0, entryIndex);
  const start = before.findLastIndex(({ consequent }) => consequent.some(unconditionallyTerminates)) + 1;
  return [...before.slice(start), entry].every(({ test }) => {
    const constant = test === null ? null : constantValue(source, test);
    return constant !== null && matches(held, constant.value, false) === false;
  });
}

function unwrapMemo(source: SourceCode, node: Node): Node {
  const value = unwrapExpression(node);
  if (value.type === "CallExpression" && !value.optional && reactHook(source, value.callee, "useMemo")) {
    const [factory] = value.arguments;
    const fn = factory === undefined || factory.type === "SpreadElement" ? null : unwrapExpression(factory);
    const returned = fn !== null && isFunction(fn) ? singleReturnExpression(fn) : null;
    if (returned !== null) return returned;
  }
  return value;
}

function knownValue(source: SourceCode, expression: Node, read: HeldRead): { readonly value: unknown } | null {
  const node = unwrapExpression(expression);
  const constant = constantValue(source, node);
  if (constant !== null) return constant;
  if (node.type === "UnaryExpression" && (node.operator === "-" || node.operator === "+")) {
    const inner = constantValue(source, node.argument);
    if (typeof inner?.value === "number") return { value: node.operator === "-" ? -inner.value : +inner.value };
  }
  const held = read(node);
  if (held !== null && held.known) return { value: held.value };
  if (node.type === "Identifier") {
    const initializer = stableConstInitializer(source, node);
    if (initializer !== null) return knownValue(source, unwrapMemo(source, initializer.value), read);
  }
  if (node.type === "MemberExpression" && !node.optional && !node.computed && getPropertyName(node) === "length") {
    const target = knownValue(source, node.object, read);
    if (typeof target?.value === "string") return { value: target.value.length };
  }
  return null;
}

interface TruthOptions {
  readonly emptyStringTruthy: boolean;
}

/** What a test gives while the timer is pending, or null when that is not known. */
function truth(source: SourceCode, expression: Node, read: HeldRead, options: TruthOptions, depth = 0): boolean | null {
  const node = unwrapExpression(expression);
  const constant = constantValue(source, node);
  if (constant !== null) return isTruthyValue(constant.value, options);
  const held = read(node);
  // An unknown value counts as set when the reset is falsy: `if (copied) return` is how such a state is tested.
  if (held !== null) return held.known ? isTruthyValue(held.value, options) : held.reset ? null : true;
  switch (node.type) {
    case "Identifier": {
      const initializer = stableConstInitializer(source, node);
      return initializer === null ? null : truth(source, unwrapMemo(source, initializer.value), read, options, depth);
    }
    case "UnaryExpression": {
      const operand = node.operator === "!" ? truth(source, node.argument, read, { emptyStringTruthy: false }, depth) : null;
      return operand === null ? null : !operand;
    }
    case "LogicalExpression":
      return logicalTruth(source, node, read, options, depth);
    case "ConditionalExpression":
      return conditionalTruth(source, node, read, options, depth);
    case "BinaryExpression":
      return comparison(source, node, read);
    case "MemberExpression":
      return recordLookup(source, node, read, options, depth);
    case "CallExpression":
      return callTruth(source, node, read, options, depth);
    default:
      return null;
  }
}

function isTruthyValue(value: unknown, { emptyStringTruthy }: TruthOptions): boolean {
  return (emptyStringTruthy && value === "") || Boolean(value);
}

function logicalTruth(
  source: SourceCode,
  node: ESTree.LogicalExpression,
  read: HeldRead,
  options: TruthOptions,
  depth: number,
): boolean | null {
  if (node.operator === "??") return null;
  const leftOptions: TruthOptions = { emptyStringTruthy: node.operator === "||" ? options.emptyStringTruthy : false };
  return combined(
    [truth(source, node.left, read, leftOptions, depth), truth(source, node.right, read, options, depth)],
    node.operator === "||",
  );
}

function conditionalTruth(
  source: SourceCode,
  node: ESTree.ConditionalExpression,
  read: HeldRead,
  options: TruthOptions,
  depth: number,
): boolean | null {
  const test = truth(source, node.test, read, { emptyStringTruthy: false }, depth);
  if (test !== null) return truth(source, test ? node.consequent : node.alternate, read, options, depth);
  const left = truth(source, node.consequent, read, options, depth);
  const right = truth(source, node.alternate, read, options, depth);
  return left !== null && left === right ? left : null;
}

function callTruth(
  source: SourceCode,
  node: ESTree.CallExpression,
  read: HeldRead,
  options: TruthOptions,
  depth: number,
): boolean | null {
  if (!node.optional) {
    const callee = unwrapExpression(node.callee);
    if (callee.type === "Identifier" && callee.name === "Boolean" && isGlobal(source, callee)) {
      const arg = soleArgument(node);
      return arg === null ? null : truth(source, arg, read, { emptyStringTruthy: false }, depth);
    }
  }
  const contained = collectionContains(source, node, read);
  if (contained !== null) return contained;
  return predicateCall(source, node, read, options, depth);
}

function collectionContains(source: SourceCode, call: ESTree.CallExpression, read: HeldRead): boolean | null {
  const argument = soleArgument(call);
  if (call.optional || argument === null) return null;
  const callee = unwrapExpression(call.callee);
  if (callee.type !== "MemberExpression" || callee.optional) return null;
  const method = getPropertyName(callee);
  if (method !== "includes" && method !== "has") return null;
  const elements = collectionElements(source, unwrapExpression(callee.object), method);
  const held = elements === null ? null : readOrConstant(source, argument, read);
  if (elements === null || held === null) return null;
  let allKnown = true;
  for (const element of elements) {
    const item = element === null || element.type === "SpreadElement" ? null : constantValue(source, element);
    if (item === null) {
      allKnown = false;
      continue;
    }
    const hit = matches(held, item.value, false);
    if (hit === true) return true;
    if (hit === null) allKnown = false;
  }
  return allKnown ? false : null;
}

function collectionElements(source: SourceCode, receiver: Node, method: "has" | "includes"): readonly (ESTree.Expression | ESTree.SpreadElement | null)[] | null {
  const resolved = receiver.type === "Identifier" ? unwrapMemo(source, stableConstInitializer(source, receiver)?.value ?? receiver) : unwrapMemo(source, receiver);
  if (method === "includes") return resolved.type === "ArrayExpression" ? resolved.elements : null;
  if (method === "has" && resolved.type === "NewExpression") {
    const ctor = unwrapExpression(resolved.callee);
    const [arg] = resolved.arguments;
    if (ctor.type !== "Identifier" || ctor.name !== "Set" || !isGlobal(source, ctor) || arg === undefined || arg.type === "SpreadElement") return null;
    const items = unwrapExpression(arg);
    const list = items.type === "Identifier" ? unwrapMemo(source, stableConstInitializer(source, items)?.value ?? items) : items;
    return list.type === "ArrayExpression" ? list.elements : null;
  }
  return null;
}

function recordLookup(
  source: SourceCode,
  member: ESTree.MemberExpression,
  read: HeldRead,
  options: TruthOptions,
  depth: number,
): boolean | null {
  if (!member.computed || member.optional) return null;
  const receiver = unwrapExpression(member.object);
  const object = receiver.type === "Identifier" ? unwrapMemo(source, stableConstInitializer(source, receiver)?.value ?? receiver) : receiver;
  if (object.type !== "ObjectExpression") return null;
  const key = knownValue(source, member.property, read);
  if (key === null || (typeof key.value !== "string" && typeof key.value !== "number")) return null;
  const keyName = String(key.value);
  let matched: Node | null = null;
  let allStatic = true;
  for (const property of object.properties) {
    if (property.type !== "Property") {
      allStatic = false;
      continue;
    }
    const name = getPropertyName(property);
    if (name === null) {
      allStatic = false;
      continue;
    }
    if (name === keyName) matched = property.value;
  }
  if (matched !== null) return truth(source, matched, read, options, depth);
  return allStatic ? false : null;
}

function predicateCall(
  source: SourceCode,
  call: ESTree.CallExpression,
  read: HeldRead,
  options: TruthOptions,
  depth: number,
): boolean | null {
  if (call.optional || depth >= 4) return null;
  const fn = stableFunction(source, call.callee);
  if (fn === null || fn.async || fn.generator) return null;
  const body = singleReturnExpression(fn);
  if (body === null) return null;
  if (call.arguments.length === 0 && fn.params.length === 0) {
    return truth(source, body, read, options, depth + 1);
  }
  const argument = soleArgument(call);
  const [param] = fn.params;
  if (argument === null || fn.params.length !== 1 || param?.type !== "Identifier") return null;
  const paramVar = fnParams(source, fn).find((variable) => variable.identifiers.includes(param));
  const argHeld = paramVar === undefined ? null : readOrConstant(source, argument, read);
  if (paramVar === undefined || argHeld === null) return null;
  const substituted: HeldRead = (expr) => {
    const unwrapped = unwrapExpression(expr);
    if (unwrapped.type === "Identifier" && findVariable(source.getScope(unwrapped), unwrapped.name) === paramVar) {
      return argHeld;
    }
    return read(expr);
  };
  return truth(source, body, substituted, options, depth + 1);
}

function readOrConstant(source: SourceCode, expression: Node, read: HeldRead): Held | null {
  const target = unwrapExpression(expression);
  const constant = constantValue(source, target);
  return read(target) ?? (constant === null ? null : { known: true, value: constant.value });
}

/** The result of `||` or `&&`, where one side equal to `decides` settles it. */
function combined(sides: readonly (boolean | null)[], decides: boolean): boolean | null {
  if (sides.includes(decides)) return decides;
  return sides.includes(null) ? null : !decides;
}

function comparison(source: SourceCode, { left, operator, right }: Extract<Node, { type: "BinaryExpression" }>, read: HeldRead): boolean | null {
  if (/^(?:>=?|<=?)$/v.test(operator)) {
    const leftVal = knownValue(source, left, read);
    const rightVal = knownValue(source, right, read);
    if (typeof leftVal?.value !== "number" || typeof rightVal?.value !== "number") return null;
    switch (operator) {
      case ">": return leftVal.value > rightVal.value;
      case ">=": return leftVal.value >= rightVal.value;
      case "<": return leftVal.value < rightVal.value;
      case "<=": return leftVal.value <= rightVal.value;
      default: return null;
    }
  }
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

function isUnmountRefTest(source: SourceCode, expression: Node): boolean {
  const node = unwrapExpression(expression);
  if (node.type === "UnaryExpression") return node.operator === "!" && isUnmountRefTest(source, node.argument);
  if (node.type === "BinaryExpression" && /^[!=]==?$/v.test(node.operator)) {
    const left = unwrapExpression(node.left);
    const right = unwrapExpression(node.right);
    if (typeof constantValue(source, left)?.value === "boolean") return isUnmountRefTest(source, right);
    if (typeof constantValue(source, right)?.value === "boolean") return isUnmountRefTest(source, left);
    return false;
  }
  const variable = refCurrentVariable(source, node);
  return variable !== null && isUnmountOnlyRef(source, variable);
}

function isUnmountOnlyRef(source: SourceCode, variable: TsVariable): boolean {
  const declarator = variable.defs[0]?.node;
  if (variable.defs.length !== 1 || declarator?.type !== "VariableDeclarator" ||
    declarator.id.type !== "Identifier" || declarator.init === null ||
    !isConstDeclaration(parentOf(declarator)) || !stableValueBinding(variable)) return false;
  const init = unwrapExpression(declarator.init);
  if (init.type !== "CallExpression" || !reactHook(source, init.callee, "useRef")) return false;
  let writes = 0;
  for (const reference of variable.references) {
    if (reference.init === true) continue;
    const target = outerExpression(reference.identifier);
    const member = parentOf(target);
    if (member?.type !== "MemberExpression" || member.object !== target ||
      getPropertyName(member) !== "current") return false;
    if (!isWrittenOrDeleted(member)) continue;
    if (!insideEmptyDepsEffect(source, member)) return false;
    writes++;
  }
  return writes > 0;
}

function insideEmptyDepsEffect(source: SourceCode, node: Node): boolean {
  const fn = enclosingFunction(node);
  if (fn === null) return false;
  if (isEmptyDepsEffectCallback(source, fn)) return true;
  const effectCb = enclosingFunction(fn);
  if (effectCb === null || !isEmptyDepsEffectCallback(source, effectCb)) return false;
  const outer = outerExpression(fn);
  const parent = parentOf(outer);
  return effectCb.body === outer || (parent?.type === "ReturnStatement" && parent.argument === outer);
}

function isEmptyDepsEffectCallback(source: SourceCode, fn: ESTree.Function | ESTree.ArrowFunctionExpression): boolean {
  const call = directArgumentCall(fn);
  if (call === null || call.arguments[0] !== outerExpression(fn) ||
    !EFFECT_HOOKS.some((hook) => reactHook(source, call.callee, hook))) return false;
  const rawDeps = call.arguments[1];
  const deps = rawDeps === undefined ? null : unwrapExpression(rawDeps);
  return deps?.type === "ArrayExpression" && deps.elements.length === 0;
}

function isBareReturn(node: Node): boolean {
  if (node.type === "ReturnStatement") return node.argument === null;
  if (node.type !== "BlockStatement" || node.body.length !== 1) return false;
  const [statement] = node.body;
  return statement?.type === "ReturnStatement" && statement.argument === null;
}

function delayedSteps(source: SourceCode, { body }: ESTree.Function | ESTree.ArrowFunctionExpression, nested = false): readonly Node[] {
  const statements: readonly Node[] = body === null ? [] : body.type === "BlockStatement" ? body.body : [body];
  return statements.flatMap((statement): readonly Node[] => {
    if (statement.type === "IfStatement" && statement.alternate === null && isUnmountRefTest(source, statement.test)) {
      if (isBareReturn(statement.consequent)) return [];
      const inner = statement.consequent.type === "BlockStatement" ? statement.consequent.body : [statement.consequent];
      return inner.flatMap((item) => delayedStep(source, item, nested));
    }
    return delayedStep(source, statement, nested);
  });
}

function delayedStep(source: SourceCode, statement: Node, nested: boolean): readonly Node[] {
  const step = unwrapChain(statement.type === "ExpressionStatement" ? statement.expression : statement);
  if (isFocusStep(step)) return [];
  const local = !nested && step.type === "CallExpression" && !step.optional && step.arguments.length === 0 ? stableFunction(source, step.callee) : null;
  return local === null ? [step] : delayedSteps(source, local, true);
}

function isFocusStep(node: Node): boolean {
  if (isFocusCall(node)) return true;
  if (node.type === "IfStatement" && node.alternate === null) {
    const expression = soleExpression(node.consequent);
    return expression !== null && isFocusCall(expression);
  }
  return node.type === "LogicalExpression" && node.operator === "&&" && isFocusCall(node.right);
}

function isFocusCall(node: Node): boolean {
  const call = unwrapChain(node);
  if (call.type !== "CallExpression") return false;
  const callee = unwrapChain(call.callee);
  return callee.type === "MemberExpression" && getPropertyName(callee) === "focus";
}

interface DelayedReset extends StateSetter {
  readonly value: Node;
  readonly held: Held | null;
}

function setterForState(source: SourceCode, state: TsVariable): StateSetter | null {
  const declarator = state.defs[0]?.node;
  if (state.defs.length !== 1 || declarator?.type !== "VariableDeclarator" ||
    declarator.id.type !== "ArrayPattern" || declarator.init === null ||
    !isConstDeclaration(parentOf(declarator))) return null;
  const [value, update] = declarator.id.elements;
  if (value?.type !== "Identifier" || update?.type !== "Identifier" || !state.identifiers.includes(value)) return null;
  const setter = findVariable(source.getScope(update), update.name);
  const binding = setter === null ? null : stateForSetter(source, setter);
  return setter !== null && binding !== null && binding.state === state ? { setter, ...binding } : null;
}

function enclosingHandlers(timer: Node, component: Node | null): readonly (ESTree.Function | ESTree.ArrowFunctionExpression)[] {
  const handlers: (ESTree.Function | ESTree.ArrowFunctionExpression)[] = [];
  for (let fn = enclosingFunction(timer); fn !== null && fn !== component; fn = enclosingFunction(fn)) {
    handlers.push(fn);
  }
  return handlers;
}

function guaranteedBefore(node: Node, timer: Node): boolean {
  if (node.range[1] > timer.range[0]) return false;
  let child = outerExpression(node);
  for (let parent = parentOf(child); parent !== null; child = parent, parent = parentOf(parent)) {
    if (contains(parent, timer)) return precedesInContainer(parent, child, timer);
    if (!fallsThroughParent(parent, child)) return false;
  }
  return false;
}

function precedesInContainer(parent: Node, child: Node, timer: Node): boolean {
  const statements: readonly Node[] | null = parent.type === "BlockStatement" ? parent.body :
    parent.type === "SwitchCase" ? parent.consequent : null;
  if (statements === null) return false;
  const start = statements.indexOf(child);
  const end = statements.findIndex((statement) => contains(statement, timer));
  return start !== -1 && end > start && !statements.slice(start + 1, end).some(unconditionallyTerminates);
}

function fallsThroughParent(parent: Node, child: Node): boolean {
  if (parent.type === "ExpressionStatement") return true;
  if (parent.type === "BlockStatement") {
    const statements: readonly Node[] = parent.body;
    return !statements.slice(statements.indexOf(child) + 1).some(unconditionallyTerminates);
  }
  if (parent.type === "IfStatement" && child !== parent.test) {
    const sibling = child === parent.consequent ? parent.alternate : parent.consequent;
    return sibling !== null && unconditionallyTerminates(sibling);
  }
  return false;
}

function runsAfterTimer(timer: Node, call: Node): boolean {
  if (inFinalizerOf(call, timer)) return true;
  let child = timer;
  for (let parent = parentOf(child); parent !== null; child = parent, parent = parentOf(parent)) {
    const statements: readonly Node[] = parent.type === "BlockStatement" ? parent.body : parent.type === "SwitchCase" ? parent.consequent : [];
    if (contains(parent, call)) return statements.length > 0;
    if (statements.slice(statements.indexOf(child) + 1).some(unconditionallyTerminates)) return false;
  }
  return false;
}

function inFinalizerOf(node: Node, timer: Node): boolean {
  for (let parent = parentOf(node); parent !== null; parent = parentOf(parent)) {
    if (parent.type === "TryStatement" && parent.finalizer !== null && contains(parent.finalizer, node) &&
      (contains(parent.block, timer) || (parent.handler !== null && contains(parent.handler, timer)))) return true;
  }
  return false;
}

function heldAt(
  source: SourceCode,
  timer: ESTree.CallExpression,
  setter: TsVariable,
  component: Node | null,
  reset: { readonly value: unknown } | null,
): Held | null {
  const handlers = enclosingHandlers(timer, component);
  const [inner] = handlers;
  if (inner === undefined) return null;
  const handlerSet = new Set(handlers);
  const calls = setter.references.flatMap(({ identifier }) => {
    const call = callOf(identifier);
    return call !== null && !call.optional ? [call] : [];
  });
  const overwritten = calls.some((call) => {
    const owner = enclosingFunction(call);
    return call.range[0] >= timer.range[1] && owner !== null && handlerSet.has(owner) && runsAfterTimer(timer, call);
  });
  if (overwritten) return null;
  const update = calls.findLast((call) => {
    if (call.range[1] > timer.range[0]) return false;
    const owner = enclosingFunction(call);
    if (owner === null || !handlerSet.has(owner)) return false;
    return owner === inner && reset !== null ? continuesTo(call, timer) : guaranteedBefore(call, timer);
  });
  const argument = update === undefined ? null : soleArgument(update);
  if (argument === null) return null;
  const constant = constantValue(source, argument);
  if (reset === null) return constant === null ? null : { known: true, value: constant.value };
  if (!dynamicValueDiffers(source, argument, reset.value)) return null;
  return constant === null ? { known: false, reset: reset.value } : { known: true, value: constant.value };
}

function singleReturnExpression(fn: ESTree.Function | ESTree.ArrowFunctionExpression): Node | null {
  if (fn.body === null) return null;
  if (fn.body.type !== "BlockStatement") return fn.body;
  const [statement] = fn.body.body;
  return fn.body.body.length === 1 && statement?.type === "ReturnStatement" ? statement.argument : null;
}

function isFilledEmptyArray(source: SourceCode, call: ESTree.CallExpression): boolean {
  const callee = unwrapExpression(call.callee);
  if (callee.type !== "MemberExpression" || callee.optional) return false;
  const method = getPropertyName(callee);
  const receiver = unwrapExpression(callee.object);
  if (method === "fill") return isArrayFillEmpty(source, call, receiver);
  if (method === "from") return isArrayFromEmpty(source, call, receiver);
  return false;
}

function isArrayFillEmpty(source: SourceCode, call: ESTree.CallExpression, receiver: Node): boolean {
  const fillArg = soleArgument(call);
  if (fillArg === null || !isEmptyText(source, fillArg) ||
    (receiver.type !== "CallExpression" && receiver.type !== "NewExpression") || receiver.arguments.length !== 1) return false;
  const ctor = unwrapExpression(receiver.callee);
  const [len] = receiver.arguments;
  return ctor.type === "Identifier" && ctor.name === "Array" && isGlobal(source, ctor) &&
    len !== undefined && constantValue(source, len)?.value !== 0;
}

function isArrayFromEmpty(source: SourceCode, call: ESTree.CallExpression, receiver: Node): boolean {
  if (receiver.type !== "Identifier" || receiver.name !== "Array" || !isGlobal(source, receiver)) return false;
  const [target, mapper] = call.arguments;
  if (target === undefined || target.type === "SpreadElement" || mapper === undefined || mapper.type === "SpreadElement") return false;
  const fn = unwrapExpression(mapper);
  const returned = isFunction(fn) ? singleReturnExpression(fn) : null;
  if (returned === null || !isEmptyText(source, returned)) return false;
  return !isZeroLengthSource(source, unwrapExpression(target));
}

function isZeroLengthSource(source: SourceCode, sourceArg: Node): boolean {
  if (sourceArg.type === "ArrayExpression") return sourceArg.elements.length === 0;
  if (sourceArg.type !== "ObjectExpression") return false;
  const lengthProp = sourceArg.properties.find((prop) =>
    prop.type === "Property" && !prop.computed && getPropertyName(prop) === "length");
  return lengthProp?.type === "Property" && constantValue(source, lengthProp.value)?.value === 0;
}

function isEmptyText(source: SourceCode, expression: Node): boolean {
  const node = unwrapExpression(expression);
  const value = node.type === "Identifier" ? unwrapExpression(stableConstInitializer(source, node)?.value ?? node) : node;
  if (value.type === "ArrayExpression") {
    return value.elements.length > 0 && value.elements.every((element) => element !== null && isEmptyText(source, element));
  }
  if (value.type === "CallExpression" && !value.optional && isFilledEmptyArray(source, value)) return true;
  return constantValue(source, value)?.value === "";
}

function refCurrentVariable(source: SourceCode, expression: Node): TsVariable | null {
  const node = unwrapExpression(expression);
  if (node.type !== "MemberExpression" || node.optional || getPropertyName(node) !== "current") return null;
  const object = unwrapExpression(node.object);
  return object.type === "Identifier" ? findVariable(source.getScope(object), object.name) : null;
}

function isComponentRef(source: SourceCode, variable: TsVariable, component: Node | null): boolean {
  const declarator = variable.defs[0]?.node;
  if (variable.defs.length !== 1 || declarator?.type !== "VariableDeclarator" ||
    declarator.id.type !== "Identifier" || declarator.init === null ||
    !isConstDeclaration(parentOf(declarator)) || !stableValueBinding(variable) ||
    enclosingFunction(declarator) !== component) return false;
  const init = unwrapExpression(declarator.init);
  return init.type === "CallExpression" && reactHook(source, init.callee, "useRef");
}

function heldRefAt(
  source: SourceCode,
  timer: ESTree.CallExpression,
  variable: TsVariable,
  component: Node | null,
): Held | null {
  const handlers = enclosingHandlers(timer, component);
  if (handlers.length === 0) return null;
  const handlerSet = new Set(handlers);
  const writes = variable.references.flatMap(({ identifier }) => {
    const target = outerExpression(identifier);
    const member = parentOf(target);
    if (member?.type !== "MemberExpression" || member.object !== target || getPropertyName(member) !== "current") return [];
    const write = parentOf(outerExpression(member));
    if (write?.type !== "AssignmentExpression" || write.operator !== "=" || write.left !== outerExpression(member)) return [];
    const owner = enclosingFunction(write);
    return owner !== null && handlerSet.has(owner) ? [write] : [];
  });
  const overwritten = writes.some((write) => write.range[0] >= timer.range[1] && runsAfterTimer(timer, write));
  if (overwritten) return null;
  const prior = writes.findLast((write) => guaranteedBefore(write, timer));
  if (prior === undefined) return null;
  const locked = constantValue(source, prior.right);
  if (locked !== null) return { known: true, value: locked.value };
  return dynamicValueDiffers(source, prior.right, false) ? { known: false, reset: false } : null;
}

function releasedRef(
  source: SourceCode,
  timer: ESTree.CallExpression,
  component: Node | null,
  assignment: ESTree.AssignmentExpression,
): { readonly variable: TsVariable; readonly held: Held; readonly reset: unknown } | null {
  if (assignment.operator !== "=") return null;
  const variable = refCurrentVariable(source, assignment.left);
  if (variable === null) return null;
  const reset = constantValue(source, assignment.right);
  if (reset === null || Boolean(reset.value)) return null;
  const held = heldRefAt(source, timer, variable, component);
  if (held === null || (held.known && !held.value)) return null;
  return { variable, held, reset: reset.value };
}

function erasesInput(source: SourceCode, timer: ESTree.CallExpression, argument: Node): boolean {
  const callback = unwrapExpression(argument);
  if (!isFunction(callback) || !waits(source, timer)) return false;
  const assignments: ESTree.AssignmentExpression[] = [];
  const resets: DelayedReset[] = [];
  for (const step of delayedSteps(source, callback)) {
    const reset = delayedReset(source, timer, step);
    if (reset !== null) resets.push(reset);
    else if (step.type === "AssignmentExpression") assignments.push(step);
    else return false;
  }
  const emptyTargets = resets.filter(({ value }) => isEmptyText(source, value));
  if (emptyTargets.length === 0) return false;
  return emptyTargets.some(({ setter, state, owner }) => {
    if (!resets.some((status) => status.state !== state && status.held !== null)) return false;
    const assignedRefs = new Set<TsVariable>();
    const released = new Map<TsVariable, { readonly held: Held; readonly reset: unknown }>();
    for (const assignment of assignments) {
      const refVar = refCurrentVariable(source, assignment.left);
      if (refVar !== null) assignedRefs.add(refVar);
      const entry = releasedRef(source, timer, owner, assignment);
      if (entry !== null) released.set(entry.variable, entry);
    }
    const refHeld = new Map<TsVariable, Held | null>();
    const heldForRef = (variable: TsVariable): Held | null => {
      if (assignedRefs.has(variable)) return null;
      const cached = refHeld.get(variable);
      if (cached !== undefined) return cached;
      const result = isComponentRef(source, variable, owner) ? heldRefAt(source, timer, variable, owner) : null;
      refHeld.set(variable, result);
      return result;
    };
    const stateHeld = new Map<TsVariable, Held | null>();
    const heldForState = (expression: Node): Held | null => {
      const node = unwrapExpression(expression);
      if (node.type !== "Identifier") return null;
      const variable = findVariable(source.getScope(node), node.name);
      if (variable === null) return null;
      const cached = stateHeld.get(variable);
      if (cached !== undefined) return cached;
      const reset = resets.find((item) => item.state === variable);
      const binding = reset ?? setterForState(source, variable);
      const result = reset?.held ?? (binding === null || binding.owner !== owner ? null : heldAt(source, timer, binding.setter, owner, null));
      stateHeld.set(variable, result);
      return result;
    };
    const pending: HeldRead = (expression) => {
      const refVar = refCurrentVariable(source, expression);
      if (refVar !== null) return released.get(refVar)?.held ?? heldForRef(refVar);
      return heldForState(expression);
    };
    const afterwards: HeldRead = (expression) => {
      const refVar = refCurrentVariable(source, expression);
      if (refVar !== null) {
        const entry = released.get(refVar);
        return entry === undefined ? heldForRef(refVar) : { known: true, value: entry.reset };
      }
      const node = unwrapExpression(expression);
      const variable = node.type === "Identifier" ? findVariable(source.getScope(node), node.name) : null;
      const reset = variable === null ? undefined : resets.find((item) => item.state === variable);
      if (reset !== undefined) {
        const constant = constantValue(source, reset.value);
        return constant === null ? null : { known: true, value: constant.value };
      }
      return heldForState(expression);
    };
    return setter.references.some(({ identifier }) => {
      const call = callOf(identifier);
      const text = call === null ? null : soleArgument(call);
      // A field that the reset also takes off the screen is meant to lose its text.
      return text !== null && isTyped(source, text, state, owner) && [pending, afterwards].every((read) => userReaches(source, identifier, owner, read));
    });
  });
}

function delayedReset(source: SourceCode, timer: ESTree.CallExpression, step: Node): DelayedReset | null {
  const target = step.type === "CallExpression" && !step.optional ? setterOf(source, step) : null;
  const value = step.type === "CallExpression" && !step.optional ? soleArgument(step) : null;
  return target === null || value === null || (constantValue(source, value) === null && !isEmptyText(source, value)) ? null :
    { ...target, value, held: heldAt(source, timer, target.setter, target.owner, constantValue(source, value)) };
}

const TYPING_EVENT_PROP = /^(?:onChange|onInput|onBeforeInput|onPaste|onKeyDown|onKeyUp|onKeyPress|onClick|onPress|onValueChange|onComplete)$/u;
const ARRAY_ITERATION_METHODS: ReadonlySet<string> = new Set([
  "map", "forEach", "filter", "flatMap", "reduce", "reduceRight", "some", "every", "find", "findIndex", "findLast", "findLastIndex", "sort",
]);

function isJsxEventProp(node: Node): boolean {
  let current = outerExpression(node);
  for (let parent = parentOf(current); parent !== null; current = parent, parent = parentOf(current)) {
    if (parent.type === "JSXExpressionContainer") {
      const attribute = parentOf(parent);
      return attribute?.type === "JSXAttribute" && attribute.name.type === "JSXIdentifier" && TYPING_EVENT_PROP.test(attribute.name.name);
    }
    const branch = (parent.type === "ConditionalExpression" && current !== parent.test) ||
      (parent.type === "LogicalExpression" && current === parent.right);
    if (!branch) return false;
  }
  return false;
}

function parameterSources(source: SourceCode, owner: Node, parameter: string): readonly (Node | null)[] {
  if (!isFunction(owner)) return [];
  const wrapped = callbackWrapper(source, owner);
  if (isJsxEventProp(wrapped)) return [null];
  const holder = parentOf(outerExpression(wrapped));
  const index = owner.params.findIndex((item) => variablesIn(item, source).some(({ name }) => name === parameter));
  const name = functionName(source, owner) ?? (holder === null ? undefined : functionName(source, holder));
  return (name?.references ?? []).flatMap(({ identifier }) => {
    if (isJsxEventProp(identifier)) return [null];
    const argument = callOf(identifier)?.arguments[index];
    return argument === undefined ? [] : [argument];
  });
}

function callbackWrapper(source: SourceCode, fn: ESTree.Function | ESTree.ArrowFunctionExpression): Node {
  const call = directArgumentCall(fn);
  return call !== null && call.arguments[0] === outerExpression(fn) && reactHook(source, call.callee, "useCallback") ? call : fn;
}

function hasEventInput(source: SourceCode, root: Node, state: TsVariable, component: Node | null, seen: ReadonlySet<TsVariable> = new Set()): boolean {
  if (hasEventTargetMember(source, root, component)) return true;
  return variablesIn(root, source).some((identifier) => {
    const variable = findVariable(source.getScope(identifier), identifier.name);
    if (variable === null || variable === state || seen.has(variable)) return false;
    const definition = variable.defs[0];
    const nextSeen = new Set([...seen, variable]);
    if (definition?.type === "Parameter") {
      return parameterSources(source, definition.node, identifier.name).some((origin) =>
        origin === null || hasEventInput(source, origin, state, component, nextSeen));
    }
    return definition?.node.type === "VariableDeclarator" && definition.node.init !== null &&
      hasEventInput(source, definition.node.init, state, component, nextSeen);
  });
}

function hasEventTargetMember(source: SourceCode, root: Node, component: Node | null): boolean {
  let found = false;
  const visit = (node: Node): boolean | void => {
    if (found) return true;
    if (node.type.startsWith("TS") && !isErasedExpression(node)) return;
    if (isEventTargetMember(source, node, component)) {
      found = true;
      return true;
    }
    return forEachAstChild(node, source.visitorKeys, visit);
  };
  visit(root);
  return found;
}

function isEventTargetMember(source: SourceCode, node: Node, component: Node | null): boolean {
  if (node.type !== "MemberExpression") return false;
  const prop = getPropertyName(node);
  if (prop !== "target" && prop !== "currentTarget") return false;
  const object = unwrapExpression(node.object);
  if (object.type !== "Identifier") return false;
  const def = findVariable(source.getScope(object), object.name)?.defs[0];
  if (def?.type !== "Parameter" || def.node === component || isArrayCallback(def.node)) return false;
  const origins = parameterSources(source, def.node, object.name);
  return origins.length === 0 || origins.includes(null);
}

function isArrayCallback(fn: Node): boolean {
  const call = directArgumentCall(fn);
  if (call === null) return false;
  const callee = unwrapExpression(call.callee);
  const method = callee.type === "MemberExpression" ? getPropertyName(callee) : null;
  return method !== null && ARRAY_ITERATION_METHODS.has(method);
}

function referencesAny(source: SourceCode, root: Node, targets: ReadonlySet<TsVariable>): boolean {
  return variablesIn(root, source).some((identifier) => {
    const variable = findVariable(source.getScope(identifier), identifier.name);
    return variable !== null && targets.has(variable);
  });
}

function isAddedValue(source: SourceCode, expression: Node, excluded: ReadonlySet<TsVariable>, seen: ReadonlySet<TsVariable> = new Set()): boolean {
  const value = unwrapExpression(expression);
  if (isEmptyText(source, value)) return false;
  const constant = constantValue(source, value);
  if (constant !== null) {
    return typeof constant.value === "string" ? constant.value.length > 0 : typeof constant.value === "number";
  }
  switch (value.type) {
    case "Identifier":
      return isAddedIdentifier(source, value, excluded, seen);
    case "ConditionalExpression":
      return isAddedValue(source, value.consequent, excluded, seen) || isAddedValue(source, value.alternate, excluded, seen);
    case "LogicalExpression":
      if (value.operator === "&&") return isAddedValue(source, value.right, excluded, seen);
      return isAddedValue(source, value.left, excluded, seen) || isAddedValue(source, value.right, excluded, seen);
    default:
      return true;
  }
}

function isAddedIdentifier(
  source: SourceCode,
  value: Identifier,
  excluded: ReadonlySet<TsVariable>,
  seen: ReadonlySet<TsVariable>,
): boolean {
  const variable = findVariable(source.getScope(value), value.name);
  if (variable !== null && excluded.has(variable)) return false;
  if (variable === null || seen.has(variable)) return true;
  const definition = variable.defs[0];
  const nextSeen = new Set([...seen, variable]);
  if (definition?.type === "Parameter") {
    const origins = parameterSources(source, definition.node, value.name);
    return origins.length === 0 || origins.some((origin) => origin === null || isAddedValue(source, origin, excluded, nextSeen));
  }
  if (definition?.node.type === "VariableDeclarator" && definition.node.init !== null) {
    return isAddedValue(source, definition.node.init, excluded, nextSeen);
  }
  return true;
}

function fnParams(source: SourceCode, fn: ESTree.Function | ESTree.ArrowFunctionExpression): readonly TsVariable[] {
  return source.getDeclaredVariables(fn).map(tsVariable).filter((variable) =>
    variable.defs.some(({ type }) => type === "Parameter"));
}

function exprAddsToState(
  source: SourceCode,
  expression: Node,
  base: ReadonlySet<TsVariable>,
  seen: ReadonlySet<TsVariable> = new Set(),
): boolean {
  const value = unwrapExpression(expression);
  switch (value.type) {
    case "BinaryExpression":
      if (value.operator !== "+") return false;
      return (referencesAny(source, value.left, base) && isAddedValue(source, value.right, base)) ||
        (referencesAny(source, value.right, base) && isAddedValue(source, value.left, base));
    case "TemplateLiteral":
      return referencesAny(source, value, base) && (
        value.quasis.some((quasi) => (quasi.value.cooked ?? "").length > 0) ||
        value.expressions.some((expr) => !referencesAny(source, expr, base) && isAddedValue(source, expr, base))
      );
    case "ArrayExpression":
      return arrayAddsToState(source, value, base);
    case "ConditionalExpression":
      return exprAddsToState(source, value.consequent, base, seen) || exprAddsToState(source, value.alternate, base, seen);
    case "LogicalExpression":
      if (value.operator === "&&") return exprAddsToState(source, value.right, base, seen);
      return exprAddsToState(source, value.left, base, seen) || exprAddsToState(source, value.right, base, seen);
    case "CallExpression":
      return callAddsToState(source, value, base);
    case "Identifier":
      return identifierAddsToState(source, value, base, seen);
    default:
      return false;
  }
}

function arrayAddsToState(source: SourceCode, value: ESTree.ArrayExpression, base: ReadonlySet<TsVariable>): boolean {
  if (!referencesAny(source, value, base)) return false;
  return value.elements.some((element) => {
    if (element === null) return false;
    const inner = element.type === "SpreadElement" ? element.argument : element;
    return !referencesAny(source, inner, base) && isAddedValue(source, inner, base);
  });
}

function callAddsToState(source: SourceCode, value: ESTree.CallExpression, base: ReadonlySet<TsVariable>): boolean {
  const callee = unwrapExpression(value.callee);
  if (callee.type !== "MemberExpression" || !referencesAny(source, callee.object, base)) return false;
  const method = getPropertyName(callee);
  if (method === "concat") {
    return value.arguments.some((arg) => arg.type !== "SpreadElement" && isAddedValue(source, arg, base));
  }
  if (method === "with") {
    const replacement = value.arguments[1];
    return replacement !== undefined && replacement.type !== "SpreadElement" && isAddedValue(source, replacement, base);
  }
  if (method === "map" || method === "flatMap") {
    const [callback] = value.arguments;
    const fn = callback === undefined || callback.type === "SpreadElement" ? null : unwrapExpression(callback);
    if (fn === null || !isFunction(fn)) return false;
    const excluded = new Set([...base, ...fnParams(source, fn)]);
    const returned = singleReturnExpression(fn);
    return returned !== null && isAddedValue(source, returned, excluded);
  }
  return false;
}

function identifierAddsToState(
  source: SourceCode,
  value: Identifier,
  base: ReadonlySet<TsVariable>,
  seen: ReadonlySet<TsVariable>,
): boolean {
  const variable = findVariable(source.getScope(value), value.name);
  if (variable === null || base.has(variable) || seen.has(variable)) return false;
  const definition = variable.defs[0];
  if (definition?.node.type !== "VariableDeclarator" || definition.node.init === null) return false;
  const nextSeen = new Set([...seen, variable]);
  if (exprAddsToState(source, definition.node.init, base, nextSeen)) return true;
  const owner = enclosingFunction(definition.node);
  return owner !== null && referencesAny(source, definition.node.init, base) &&
    variableMutatedWithAddedValue(source, variable, owner, base);
}

function variableMutatedWithAddedValue(
  source: SourceCode,
  variable: TsVariable,
  owner: ESTree.Function | ESTree.ArrowFunctionExpression,
  base: ReadonlySet<TsVariable>,
): boolean {
  const excluded = new Set([...base, variable]);
  return variable.references.some(({ identifier, init }) => {
    if (init === true || enclosingFunction(identifier) !== owner) return false;
    const target = outerExpression(identifier);
    const parent = parentOf(target);
    if (parent?.type !== "MemberExpression" || parent.object !== target) return false;
    const assignment = parentOf(outerExpression(parent));
    if (assignment?.type === "AssignmentExpression" && assignment.left === outerExpression(parent)) {
      return isAddedValue(source, assignment.right, excluded);
    }
    const call = parentOf(outerExpression(parent));
    if (call?.type === "CallExpression" && call.callee === outerExpression(parent)) {
      const method = getPropertyName(parent);
      if (method === "push" || method === "unshift") {
        return call.arguments.some((arg) => arg.type !== "SpreadElement" && isAddedValue(source, arg, excluded));
      }
      if (method === "splice") {
        return call.arguments.slice(2).some((arg) => arg.type !== "SpreadElement" && isAddedValue(source, arg, excluded));
      }
    }
    return false;
  });
}

function isTyped(source: SourceCode, expression: Node, state: TsVariable, component: Node | null): boolean {
  const value = unwrapExpression(expression);
  if (isFunction(value)) {
    const base = new Set<TsVariable>([state, ...fnParams(source, value)]);
    return (value.body !== null && hasEventInput(source, value.body, state, component)) ||
      updaterAddsToState(source, value, base);
  }
  return hasEventInput(source, value, state, component) || exprAddsToState(source, value, new Set([state]));
}

function updaterAddsToState(source: SourceCode, fn: ESTree.Function | ESTree.ArrowFunctionExpression, base: ReadonlySet<TsVariable>): boolean {
  if (fn.body === null) return false;
  if (fn.body.type !== "BlockStatement") return exprAddsToState(source, fn.body, base);
  let added = false;
  const visit = (node: Node): boolean | void => {
    if (added) return true;
    if ((node.type.startsWith("TS") && !isErasedExpression(node)) || (node !== fn && isFunction(node))) return;
    if (node.type === "ReturnStatement" && node.argument !== null && exprAddsToState(source, node.argument, base)) {
      added = true;
      return true;
    }
    return forEachAstChild(node, source.visitorKeys, visit);
  };
  visit(fn.body);
  return added;
}

function userReaches(source: SourceCode, node: Node, boundary: Node | null, read: HeldRead, event = false, seen: ReadonlySet<TsVariable> = new Set()): boolean {
  let child = node;
  let found = event;
  const ctx: JsxContext = { control: null, eventName: null, inTrigger: false };
  for (let parent = parentOf(child); parent !== null && child !== boundary; child = parent, parent = parentOf(parent)) {
    updateJsxContext(ctx, parent, child);
    if (blocks(source, parent, child, read, ctx)) return false;
    found ||= parent.type === "JSXAttribute" && parent.name.type === "JSXIdentifier" && TYPING_EVENT_PROP.test(parent.name.name);
    const name = parent === boundary ? undefined : functionName(source, parent);
    if (name !== undefined) {
      return !seen.has(name) && name.references.some(({ identifier, init }) =>
        init !== true && userReaches(source, identifier, boundary, read, found, new Set([...seen, name])));
    }
  }
  return found;
}

export default defineRule({
  meta: {
    type: "problem",
    docs: { description: "Avoid discarded timers that reset React state or DOM classes after a newer update.", url: docsUrl(NAME) },
    schema: [],
    messages: {
      noOverlappingStateResetTimer: "This discarded timeout can reset feedback after a newer invocation of the same handler, cutting it short. Cancel the previous timeout when scheduling a new one for the same state or element, or use effect cleanup with a distinct update token.",
      resetErasesInput: "This timeout empties a field that the user can already fill again, so it erases what they typed in the meantime. Keep the timeout id, clear any pending one before scheduling another, and clear it on unmount and when the user types (which must then also replace a full field). Or bump a ref counter on every edit and on unmount, and check it in the callback.",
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
        const single = callbackCall(argument);
        if (single !== null && (overlappingClassReset(source, node, single.call, single.guard) ||
          (single.guard === null && overlappingStateReset(source, node, single.call)))) {
          context.report({ node, messageId: "noOverlappingStateResetTimer" });
        } else if (erasesInput(source, node, argument)) {
          context.report({ node, messageId: "resetErasesInput" });
        }
      },
    };
  },
});
