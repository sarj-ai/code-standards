/**
 * @fileoverview require-disclosure-state — a button that shows and hides content must tell a screen reader which of the two it did.
 */

import { defineRule, type ESTree, type Node, type SourceCode, type TsVariable } from "../types.js";
import { contains, forEachOwnAstChild, parentOf, rootIdentifier, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { attributeText, hasHiddenAncestor, isHidden, staticText } from "../utils/jsx-accessibility.js";
import { reactHook } from "../utils/react-prop-bindings.js";
import { enclosingFunction, localValue, stableValueBinding } from "../utils/stable-value-binding.js";
import { stateForSetter } from "../utils/state-for-setter.js";
import { findVariable, getPropertyName } from "../utils/static-string.js";
import { calledName, functionNode, isProductCode, some, someValue } from "./_server-reads.js";
import { effectiveAttribute } from "./_web-jsx.js";

const NAME = "require-disclosure-state";
/** With one of these, the button tells its state, or its name or props come from elsewhere. */
const STATE_ATTRIBUTES: readonly string[] = ["aria-expanded", "aria-pressed", "aria-checked", "aria-selected", "aria-current", "aria-labelledby", "asChild", "render"];
const NAMING_ATTRIBUTE = /^(?:title|alt|children)$/u;
/** What a component does with its other props is unknown: they can be words, or a state that it announces. */
const LOOK_OR_HANDLER = /^(?:on[A-Z]|class|style$|variant$|size$|color$|icon|key$|ref$|animate$)/u;
const ICON_NAME = /icon|chevron|arrow|caret/iu;
const MODAL_NAME = /^(?:dialog|.*(?:Dialog|Modal)(?:\.\w+)?)$/u;
/** These draw nothing themselves. */
const WRAPPER_NAME = /(?:Suspense|ErrorBoundary|Portal|AnimatePresence|Fragment)$/u;
const TOOLTIP_NAME = /tooltip/iu;
const TRIGGER_PROP = /render|trigger/iu;
const TOGGLE_PROP = /^(?:on|handle)?toggle(.*)$/iu;
/** A component with one of these has another handler for its content, so a plain `onToggle` is for something else. */
const OPEN_HANDLER = /^on(?:Open|Expand|Collapse)(?:Change|edChange)?$/u;
const OPEN_PROP = /^(?:is)?(?:open|opened|expanded|collapsed|shown|visible|hidden|minimized)$/iu;
const MOTION = /^(?:motion|m)$/u;
const WORD = /[\p{L}\p{N}]/u;
const EQUALITY = /^[!=]==?$/u;
const MEMBERSHIP = /^(?:has|includes)$/u;
const CLOSED = /^(?:null|undefined|""|''|-1|false)$/u;

type Condition = ESTree.ConditionalExpression | ESTree.LogicalExpression;

/** What a click flips: a boolean, or whether a state is or holds the id of this button's content. */
interface Toggle {
  readonly state: TsVariable;
  /** The source of the id, as the button sees it; null for a boolean. */
  readonly id: string | null;
}

/** The parameters of a local function and the source of what its caller passes for them. */
type Given = ReadonlyMap<TsVariable, string>;

function isButton({ name }: ESTree.JSXOpeningElement): boolean {
  if (name.type === "JSXIdentifier") return name.name === "button" || name.name === "Button";
  return name.type === "JSXMemberExpression" && name.object.type === "JSXIdentifier" && MOTION.test(name.object.name) && name.property.name === "button";
}

function variableOf(source: SourceCode, node: Node): TsVariable | null {
  const name = unwrapExpression(node);
  return name.type === "Identifier" ? findVariable(source.getScope(name), name.name) : null;
}

function resolve(source: SourceCode, node: Node): Node {
  const value = unwrapExpression(node);
  return value.type === "Identifier" ? unwrapExpression(localValue(source, value) ?? value) : value;
}

/** The function behind an inline handler, a local name or `useCallback`. */
function handlerOf(source: SourceCode, node: Node): ReturnType<typeof functionNode> {
  const value = resolve(source, node);
  const isMemo = value.type === "CallExpression" && reactHook(source, value.callee, "useCallback");
  return functionNode(isMemo && value.arguments[0] !== undefined ? unwrapExpression(value.arguments[0]) : value);
}

/** The value an updater returns, when that is all it does. */
function returned(updater: Node): Node | null {
  const body = functionNode(updater)?.body;
  const only = body?.type === "BlockStatement" ? body.body[0] : body;
  const value = only?.type === "ReturnStatement" ? only.argument : only;
  return value == null ? null : unwrapExpression(value);
}

/** Finds what a click flips, in the handler itself and in the local functions it calls. */
class ToggleFinder {
  readonly #source: SourceCode;
  readonly #seen = new Set<Node>();
  readonly #toggles: Toggle[] = [];

  constructor(source: SourceCode) {
    this.#source = source;
  }

  find(click: Node): readonly Toggle[] {
    const handler = handlerOf(this.#source, click);
    if (handler === null) this.#toggles.push(...this.#ofProp(click, []));
    else this.#visitFunction(handler, new Map());
    return this.#toggles;
  }

  #visitFunction(fn: Node, given: Given): void {
    const body = functionNode(fn)?.body;
    if (body == null || this.#seen.has(fn)) return;
    this.#seen.add(fn);
    const visit = (node: Node): void => {
      if (functionNode(node) !== null) return;
      if (node.type === "CallExpression") this.#visitCall(node, given);
      forEachOwnAstChild(node, visit);
    };
    visit(body);
  }

  #visitCall(call: ESTree.CallExpression, given: Given): void {
    const setter = variableOf(this.#source, call.callee);
    const binding = setter === null ? null : stateForSetter(this.#source, setter);
    if (binding !== null) {
      const id = this.#flipped(call, binding.state);
      if (id !== undefined) this.#toggles.push({ state: binding.state, id: id === null ? null : this.#textOf(id, given) });
      return;
    }
    const called = setter === null ? null : handlerOf(this.#source, call.callee);
    if (called === null) {
      this.#toggles.push(...this.#ofProp(call.callee, call.arguments));
      return;
    }
    this.#visitFunction(called, new Map(called.params.flatMap((parameter, index) => {
      const argument = call.arguments[index];
      const variable = variableOf(this.#source, parameter);
      return argument === undefined || variable === null ? [] : [[variable, this.#textOf(argument, given)]];
    })));
  }

  /** The id that a setter call adds or removes, null when it negates the state, and undefined when it does neither. */
  #flipped(call: ESTree.CallExpression, state: TsVariable): Node | null | undefined {
    const [argument] = call.arguments;
    if (argument === undefined) return undefined;
    const updater = functionNode(argument);
    const isCurrent = (node: Node): boolean => {
      const variable = variableOf(this.#source, node);
      return variable !== null && (variable === state || updater?.params[0] !== undefined && variable.identifiers[0] === updater.params[0]);
    };
    const next = updater === null ? unwrapExpression(argument) : returned(argument);
    if (next?.type === "UnaryExpression" && next.operator === "!" && isCurrent(next.argument)) return null;
    if (next?.type === "ObjectExpression") return this.#negatedKey(next, isCurrent);
    if (next?.type !== "ConditionalExpression") return this.#addedAndDeleted(updater ?? enclosingFunction(call), updater === null ? variableOf(this.#source, argument) : undefined);
    const test = resolve(this.#source, next.test);
    if (test.type === "CallExpression") return memberOf(test, isCurrent);
    // `open ? false : true`
    const isNegation = isCurrent(test) && this.#source.getText(next.consequent) === "false" && this.#source.getText(next.alternate) === "true";
    if (isNegation) return null;
    if (test.type !== "BinaryExpression" || !EQUALITY.test(test.operator)) return undefined;
    const id = isCurrent(test.left) ? test.right : isCurrent(test.right) ? test.left : undefined;
    const [closed, opened] = test.operator.startsWith("!") ? [next.alternate, next.consequent] : [next.consequent, next.alternate];
    return id !== undefined && CLOSED.test(this.#source.getText(closed)) && this.#source.getText(opened) === this.#source.getText(id) ? id : undefined;
  }

  /** The key in `{ ...open, [key]: !open[key] }`. */
  #negatedKey(record: ESTree.ObjectExpression, isCurrent: (node: Node) => boolean): Node | undefined {
    for (const entry of record.properties) {
      if (entry.type !== "Property" || entry.value.type !== "UnaryExpression") continue;
      const old = unwrapExpression(entry.value.argument);
      if (old.type === "MemberExpression" && isCurrent(old.object) && this.#source.getText(old.property) === this.#source.getText(entry.key)) return entry.key;
    }
    return undefined;
  }

  /** The id that a function both adds to a set and deletes from it: any set in an updater, else the one that the setter gets. */
  #addedAndDeleted(fn: Node | null, stored: TsVariable | null | undefined): Node | undefined {
    const ids: Record<"add" | "delete", Node[]> = { add: [], delete: [] };
    if (fn !== null) some(fn, (node) => {
      if (node.type !== "CallExpression" || node.callee.type !== "MemberExpression" || node.arguments[0] === undefined) return false;
      const name = getPropertyName(node.callee);
      const isStored = stored === undefined || variableOf(this.#source, node.callee.object) === stored;
      if (isStored && (name === "add" || name === "delete")) ids[name].push(node.arguments[0]);
      return false;
    });
    return ids.add.find((added) => ids.delete.some((deleted) => this.#source.getText(added) === this.#source.getText(deleted)));
  }

  /** `onToggle` beside a prop such as `open`, or `onOpenChange(!open)` with both from the props. */
  #ofProp(callee: Node, given: readonly Node[]): readonly Toggle[] {
    const variable = variableOf(this.#source, callee);
    // The function that takes both as props, or the declaration that destructures both.
    const owner = variable?.defs[0]?.node;
    if (variable === null || owner === undefined) return [];
    const [first] = given.map(unwrapExpression);
    const negated = first?.type === "UnaryExpression" ? variableOf(this.#source, first.argument) : null;
    const toggled = TOGGLE_PROP.exec(variable.name)?.[1]?.toLowerCase();
    const props = this.#source.getDeclaredVariables(owner) as TsVariable[];
    const isForOther = toggled === "" && props.some(({ name }) => OPEN_HANDLER.test(name));
    const isToggled = (prop: string): boolean => toggled !== undefined && !isForOther && prop.includes(toggled) && (OPEN_PROP.test(prop) || OPEN_PROP.test(prop.replace(toggled, "")));
    return props
      .filter((prop) => prop === negated || isToggled(prop.name.toLowerCase()))
      .map((state) => ({ state, id: null }));
  }

  /** The source of a value with the parameters of the function around it replaced. */
  #textOf(node: Node, given: Given): string {
    const text = this.#source.getText(node);
    const root = rootIdentifier(node);
    const variable = root === null ? null : variableOf(this.#source, root);
    const passed = variable === null ? undefined : given.get(variable);
    return passed === undefined || variable === null ? text : passed + text.slice(variable.name.length);
  }
}

/** The id in `open.has(id)` or `open.includes(id)`. */
function memberOf(call: ESTree.CallExpression, isState: (node: Node) => boolean): Node | undefined {
  const { callee } = call;
  return callee.type === "MemberExpression" && MEMBERSHIP.test(getPropertyName(callee) ?? "") && isState(callee.object) ? call.arguments[0] : undefined;
}

/** What conditions and words come to while a toggle is open and while it is closed. */
interface ToggledCode {
  /** Where a value is used: in place, or wherever the constant is that it is stored in. */
  usesOf(value: Node): readonly Node[];
  /** What a condition comes to in one state; null when that depends on something else. */
  evaluate(input: Node, isOn: boolean): boolean | null;
  /** Whether a condition holds in just one state. */
  changes(condition: Node): boolean;
  /** Whether the button, or the tooltip around it, has other words in each state. Words that only one state adds, or an icon that changes, name neither. */
  changesName(named: ESTree.JSXElement): boolean;
}

class StateReader implements ToggledCode {
  readonly #source: SourceCode;
  readonly #toggle: Toggle;
  /** The slice of the branches that are read for words, in a condition that has nothing to do with the state. */
  #branches: readonly [start: number, end: number] = [0, 2];
  /** Two memoized callbacks can name each other. */
  readonly #reading = new Set<Node>();

  constructor(source: SourceCode, toggle: Toggle) {
    this.#source = source;
    this.#toggle = toggle;
  }

  usesOf(value: Node): readonly Node[] {
    const declarator = parentOf(value);
    const variable = declarator?.type === "VariableDeclarator" ? variableOf(this.#source, declarator.id) : null;
    return [value, ...variable?.references.map(({ identifier }) => identifier) ?? []];
  }

  /** Whether a value depends on the state, also through locals. A variable that is written later may. */
  #reads(node: Node, seen = new Set<Node>()): boolean {
    return someValue(node, (part) => {
      const variable = part.type === "Identifier" ? variableOf(this.#source, part) : null;
      if (variable === null || variable === this.#toggle.state) return variable !== null;
      const definition = variable.defs[0];
      const declarator = definition?.type === "Variable" ? definition.node as ESTree.VariableDeclarator : null;
      if (declarator !== null && !stableValueBinding(variable)) return true;
      const value = definition?.type === "FunctionName" ? definition.node : declarator?.init ?? null;
      if (value === null || seen.has(value)) return false;
      seen.add(value);
      return this.#reads(value, seen);
    });
  }

  evaluate(input: Node, isOn: boolean): boolean | null {
    const node = unwrapExpression(input);
    if (this.#isState(node)) return isOn;
    if (node.type === "UnaryExpression" && node.operator === "!") {
      const inner = this.evaluate(node.argument, isOn);
      return inner === null ? null : !inner;
    }
    if (node.type === "LogicalExpression") {
      const decisive = node.operator === "||";
      return [node.left, node.right].some((side) => this.evaluate(side, isOn) === decisive) ? decisive : null;
    }
    if (node.type === "BinaryExpression" && EQUALITY.test(node.operator)) return this.#compare(node, node.operator.startsWith("=") === isOn);
    const key = node.type === "CallExpression" ? memberOf(node, (object) => this.#isState(object))
      : node.type === "MemberExpression" && node.computed && this.#isState(node.object) ? node.property : undefined;
    if (key !== undefined) return this.#source.getText(key) === this.#toggle.id ? isOn : null;
    return this.#constant(node, (init) => this.evaluate(init, isOn));
  }

  changes(condition: Node): boolean {
    return this.evaluate(condition, true) !== this.evaluate(condition, false);
  }

  changesName(named: ESTree.JSXElement): boolean {
    // `busy ? "Show" : open ? "Hide" : "Show"` has "Show" in both states, unless each branch is read alone.
    return ([[0, 1], [1, 2], [0, 2]] as const).some((branches) => {
      this.#branches = branches;
      const on = new Set(this.#wordsOfElement(named, true));
      const off = new Set(this.#wordsOfElement(named, false));
      return !on.isSubsetOf(off) && !off.isSubsetOf(on);
    });
  }

  /** A comparison of the state with its id, which gives `whenId`, or with no id at all. */
  #compare({ left, right }: { readonly left: Node; readonly right: Node }, whenId: boolean): boolean | null {
    const other = this.#isState(left) ? right : this.#isState(right) ? left : null;
    const text = other === null ? "" : this.#source.getText(other);
    if (this.#toggle.id === null) return null;
    if (text === this.#toggle.id) return whenId;
    return CLOSED.test(text) ? !whenId : null;
  }

  #wordsOfElement(node: ESTree.JSXElement, isOn: boolean): readonly string[] {
    const opening = node.openingElement;
    if (isHidden(opening, this.#source)) return [];
    const isOpaque = opening.name.type === "JSXIdentifier" && /^[A-Z]/u.test(opening.name.name) && !ICON_NAME.test(opening.name.name);
    const label = effectiveAttribute(opening, ["aria-label"]);
    const attributes = opening.attributes.flatMap((entry) => {
      const isWord = entry.type === "JSXAttribute" && entry.name.type === "JSXIdentifier" && (isOpaque ? !LOOK_OR_HANDLER.test(entry.name.name) : NAMING_ATTRIBUTE.test(entry.name.name));
      return isWord && entry.value !== null ? [entry.value] : [];
    });
    return [...attributes, ...label?.type === "JSXAttribute" && label.value !== null ? [label.value] : node.children].flatMap((part) => this.#words(part, isOn));
  }

  /** The words that a value shows in one state. Code that this file doesn't tell stands for itself. */
  #words(input: Node, isOn: boolean): readonly string[] {
    const node = unwrapExpression(input);
    const text = node.type === "JSXText" ? node.value.trim() : staticText(node);
    if (text !== null) return WORD.test(text) ? [text] : [];
    if (node.type === "JSXElement") return this.#wordsOfElement(node, isOn);
    if (node.type === "ConditionalExpression" || node.type === "LogicalExpression" && node.operator === "&&") {
      const { test, views } = partsOf(node);
      const holds = this.evaluate(test, isOn);
      // A condition that only one state rules out may hold in the other. One that has nothing to do with the state can show either view.
      const first = holds ?? this.evaluate(test, !isOn) === false ? 0 : 1;
      const shown = this.#isUnrelated(test) ? views.slice(...this.#branches) : views.slice(first, first + 1);
      return shown.flatMap((view) => this.#words(view, isOn));
    }
    if (node.type !== "JSXFragment" && node.type !== "JSXExpressionContainer" && !this.#reads(node)) return [this.#source.getText(node)];
    const constant = this.#constant(node, (init) => this.#words(init, isOn));
    if (constant !== null) return constant;
    if (node.type === "Identifier") return [String(isOn)];
    const words: string[] = [];
    forEachOwnAstChild(node, (child) => { words.push(...this.#words(child, isOn)); });
    return words;
  }

  #isUnrelated(test: Node): boolean {
    return this.evaluate(test, true) === null && this.evaluate(test, false) === null;
  }

  #isState(node: Node): boolean {
    return variableOf(this.#source, node) === this.#toggle.state;
  }

  /** Reads what a local constant is set to; null when the node isn't one. */
  #constant<Answer>(node: Node, read: (init: Node) => Answer): Answer | null {
    const init = node.type === "Identifier" ? localValue(this.#source, node) : null;
    if (init === null || this.#reading.has(init)) return null;
    this.#reading.add(init);
    const answer = read(init);
    this.#reading.delete(init);
    return answer;
  }
}

/** The test of a condition, and what it gives when the test holds and when not. */
function partsOf(node: Condition): { readonly test: Node; readonly views: readonly Node[] } {
  return node.type === "LogicalExpression" ? { test: node.left, views: [node.right] } : { test: node.test, views: [node.consequent, node.alternate] };
}

/** Whether a view draws content, other than a modal dialog, which takes the focus and is announced itself. */
function drawsContent(source: SourceCode, view: Node): boolean {
  const parts: Node[] = [];
  some(view, (part) => {
    parts.push(part);
    return false;
  });
  const elements = parts.flatMap((part) => part.type === "JSXElement" && !isInAttribute(part) ? [part.openingElement] : []);
  const outer = elements.map(({ name }) => source.getText(name)).find((name) => MODAL_NAME.test(name) || !WRAPPER_NAME.test(name));
  const isModal = outer !== undefined && MODAL_NAME.test(outer) || elements.some((opening) => effectiveAttribute(opening, ["aria-modal"])?.type === "JSXAttribute" && attributeText(opening, "aria-modal") !== "false");
  return !isModal && (elements.length > 0 || parts.some((part) => part.type === "JSXFragment" || calledName(part) === "children"));
}

/** Whether content outside the button is shown in one state only. Two views that swap don't count, and neither does content that holds the button. */
function hidesContent(source: SourceCode, reader: ToggledCode, button: Node, conditions: readonly Condition[], buttons: readonly Node[]): boolean {
  const shownIn = new Set<boolean>();
  for (const condition of conditions) {
    const { test, views } = partsOf(condition);
    if (contains(condition, button) && reader.changes(test)) return false;
    // A tick or a badge on another button is no content.
    if (isInAttribute(condition) || reader.usesOf(condition).some((use) => buttons.some((other) => contains(other, use)))) continue;
    views.forEach((view, index) => {
      const states = [true, false].filter((isOn) => reader.evaluate(test, isOn) !== (index === 1));
      if (states.length === 1 && drawsContent(source, view)) states.forEach((isOn) => shownIn.add(isOn));
    });
  }
  return shownIn.size === 1;
}

function isInAttribute(node: Node): boolean {
  for (let parent = parentOf(node); parent !== null && parent.type !== "JSXElement"; parent = parentOf(parent)) if (parent.type === "JSXAttribute") return true;
  return false;
}

/** Whether the component around the button may hand it more props, as Radix triggers do with `asChild` or `trigger={<button />}`. */
function isSlotted(button: Node): boolean {
  const parent = parentOf(button);
  if (parent?.type === "JSXElement") return effectiveAttribute(parent.openingElement, ["asChild"])?.type === "JSXAttribute";
  const slot = parent === null ? null : parentOf(parent);
  return slot?.type === "JSXAttribute" && slot.name.type === "JSXIdentifier" && TRIGGER_PROP.test(slot.name.name);
}

/** Whether the button can only be used in one of the two states, so that nobody hears it in the other. */
function isDisabledByState(reader: ToggledCode, button: ESTree.JSXOpeningElement): boolean {
  const disabled = effectiveAttribute(button, ["disabled"]);
  if (disabled?.type !== "JSXAttribute" || disabled.value?.type !== "JSXExpressionContainer") return false;
  const { expression } = disabled.value;
  return reader.changes(expression) && [true, false].some((isOn) => reader.evaluate(expression, isOn) === true);
}

/** The tooltip that holds the button. Many kits name an icon button by the text of its tooltip. */
function tooltipAround(button: Node): ESTree.JSXElement | null {
  const parent = parentOf(button);
  return parent?.type === "JSXElement" && parent.openingElement.name.type === "JSXIdentifier" && TOOLTIP_NAME.test(parent.openingElement.name.name) ? parent : null;
}

export default defineRule({
  meta: {
    type: "problem",
    docs: { description: "Require a button that shows and hides content to expose its state.", url: docsUrl(NAME) },
    schema: [],
    messages: {
      missingState:
        "This button shows and hides content, but a screen reader announces it the same way in both states. Give it `aria-expanded`, with a value that is true while the content is shown. If it selects something or turns a mode on and off instead, use `aria-pressed`.",
    },
  },
  createOnce(context) {
    let buttons: ESTree.JSXElement[] = [];
    let conditions: Condition[] = [];

    function check(node: ESTree.JSXElement): void {
      const source = context.sourceCode;
      const opening = node.openingElement;
      const click = effectiveAttribute(opening, ["onClick"]);
      if (click?.type !== "JSXAttribute" || click.value?.type !== "JSXExpressionContainer" || effectiveAttribute(opening, STATE_ATTRIBUTES) !== undefined ||
        !/^(?:button)?$/u.test(attributeText(opening, "role") ?? "?") || isHidden(opening, source) || hasHiddenAncestor(node, source) || isSlotted(node)) return;
      const isSilent = new ToggleFinder(source).find(click.value.expression).some((toggle) => {
        const reader = new StateReader(source, toggle);
        return !isDisabledByState(reader, opening) && hidesContent(source, reader, node, conditions, buttons) && !reader.changesName(tooltipAround(node) ?? node);
      });
      if (isSilent) context.report({ node: opening, messageId: "missingState" });
    }

    return {
      before() {
        if (!/\bonClick\b/u.test(context.sourceCode.text) || !isProductCode(context)) return false;
        buttons = [];
        conditions = [];
        return true;
      },
      JSXElement(node) {
        if (isButton(node.openingElement)) buttons.push(node);
      },
      ConditionalExpression(node) {
        conditions.push(node);
      },
      LogicalExpression(node) {
        if (node.operator === "&&") conditions.push(node);
      },
      "Program:exit"() {
        buttons.forEach(check);
      },
    };
  },
});
