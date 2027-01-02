/**
 * @fileoverview require-disclosure-state — a button that shows and hides content must tell a screen reader which of the two it did.
 */

import { defineRule, type ESTree, type Identifier, type Node, type SourceCode, type TsVariable } from "../types.js";
import { contains, forEachOwnAstChild, isNullish, parentOf, rootIdentifier, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { attributeText, hasHiddenAncestor, importedComponent, intrinsicTag, isHidden, staticText } from "../utils/jsx-accessibility.js";
import { reactHook } from "../utils/react-prop-bindings.js";
import { enclosingFunction, localValue, stableValueBinding } from "../utils/stable-value-binding.js";
import { stateForSetter } from "../utils/state-for-setter.js";
import { findVariable, getPropertyName } from "../utils/static-string.js";
import { calledName, forEachValue, functionNode, isProductCode, some, someValue } from "./_server-reads.js";
import { effectiveAttribute } from "./_web-jsx.js";

const NAME = "require-disclosure-state";
/** With one of these, the button tells its state, or its name or props come from elsewhere. */
const STATE_ATTRIBUTES: readonly string[] = ["aria-expanded", "aria-pressed", "aria-checked", "aria-selected", "aria-current", "aria-labelledby", "asChild", "render"];
const STATE_ATTRIBUTE_SET: ReadonlySet<string> = new Set(STATE_ATTRIBUTES);
const BUTTON_COMPONENTS: ReadonlySet<string> = new Set(["Button", "Press"]);
const WRAPPER_HOC = /^(?:forwardRef|memo)$/u;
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
const OPEN_PROP_SUFFIX = /^(?:is)?(?:open|opened|expanded|collapsed|shown|visible|hidden|minimized)$|(?:Open|Opened|Expanded|Collapsed|Shown|Visible|Hidden|Minimized)$/u;
const ROTATION_ATTR = /^(?:className|class|style|animate|transform)$/u;
const ROTATION_CUE = /\brotate\b|rotate[XYZ]?\(|-?rotate-\d|-?rotate-\[|scale[XY]?\(\s*-1\s*\)|-scale-[xy]-100/iu;
const TEMPLATE_ROTATION_CUE = /rotate[XYZ]?\(|scale[XY]?\(/iu;
const ICON_STATE_PROP = /^(?:name|direction|rotate|rotated)$/u;
const ICON_PACKAGE = /^(?:lucide-react|@heroicons\/|react-icons\/|@radix-ui\/react-icons|@tabler\/icons-react|phosphor-react|@phosphor-icons\/)/u;
const TEXT_CARRYING_PROP = /^(?:text|label|defaultMessage|message|en|ar)$/u;
const I18N_ID_PROP = /^(?:id|i18nKey)$/u;
const I18N_COMPONENT = /^(?:Trans|FormattedMessage|T|Msg|Message|LocalizedText|I18nText)$/u;
const NON_BUTTON_PRESSED_ROLE = /^(?:presentation|none)$/u;
const WORD = /[\p{L}\p{N}]/u;
const EDGE_PUNCTUATION = /^[\s()[\]:,·•]+|[\s()[\]:,·•]+$/gu;
const BOUNDARY_START = /^[\s()[\]:,·•]/u;
const BOUNDARY_END = /[\s()[\]:,·•]$/u;
const EQUALITY = /^[!=]==?$/u;
const MEMBERSHIP = /^(?:has|includes)$/u;
const CLOSED = /^(?:null|undefined|""|''|-1|false)$/u;

type Condition = ESTree.ConditionalExpression | ESTree.LogicalExpression;

/** What a click flips: a boolean, or whether a state is or holds the id of this button's content. */
interface Toggle {
  readonly state: TsVariable;
  /** The source of the id, as the button sees it; null for a boolean. */
  readonly id: string | null;
  /** True when the toggle comes from a component prop paired with an open/collapsed-style prop. */
  readonly fromProp: boolean;
}

/** The parameters of a local function and the source of what its caller passes for them. */
type Given = ReadonlyMap<TsVariable, string>;

function explicitAttribute(opening: ESTree.JSXOpeningElement, name: string): ESTree.JSXAttribute | undefined {
  for (let index = opening.attributes.length - 1; index >= 0; index -= 1) {
    const entry = opening.attributes[index];
    if (entry?.type === "JSXAttribute" && entry.name.type === "JSXIdentifier" && entry.name.name === name) return entry;
  }
  return undefined;
}

function isButton(
  opening: ESTree.JSXOpeningElement,
  source: SourceCode,
  cache: Map<TsVariable, boolean>,
  seen = new Set<TsVariable>(),
): boolean {
  if (intrinsicTag(opening) === "button") return true;
  if (opening.name.type !== "JSXIdentifier") return false;
  if (BUTTON_COMPONENTS.has(opening.name.name)) return true;
  return /^[A-Z]/u.test(opening.name.name) && isLocalThinButtonWrapper(source, opening.name, cache, seen);
}

function isLocalThinButtonWrapper(
  source: SourceCode,
  name: ESTree.JSXIdentifier,
  cache: Map<TsVariable, boolean>,
  seen: Set<TsVariable>,
): boolean {
  const variable = findVariable(source.getScope(name), name.name);
  if (variable === null) return false;
  const cached = cache.get(variable);
  if (cached !== undefined) return cached;
  if (seen.has(variable)) return false;
  seen.add(variable);
  const init = localValue(source, name);
  const fn = init === null ? null : unwrapWrapperFunction(source, init);
  const forwarded = fn === null ? new Set<TsVariable>() : forwardedPropsVariables(source, fn);
  let result = false;
  if (fn !== null && forwarded.size > 0) {
    const returns = returnedExpressions(fn).map(unwrapExpression).filter((expr) => !isNullish(expr));
    result = returns.length > 0 && returns.every((expr) => isThinButtonReturn(expr, source, forwarded, cache, seen));
  }
  seen.delete(variable);
  cache.set(variable, result);
  return result;
}

function isThinButtonReturn(
  expr: Node,
  source: SourceCode,
  forwarded: ReadonlySet<TsVariable>,
  cache: Map<TsVariable, boolean>,
  seen: Set<TsVariable>,
): boolean {
  if (expr.type !== "JSXElement") return false;
  const inner = expr.openingElement;
  const setsState = inner.attributes.some((entry) =>
    entry.type === "JSXAttribute" && entry.name.type === "JSXIdentifier" && STATE_ATTRIBUTE_SET.has(entry.name.name),
  );
  const spreadsForwarded = inner.attributes.some((entry) => {
    if (entry.type !== "JSXSpreadAttribute") return false;
    const spreadVar = variableOf(source, entry.argument);
    return spreadVar !== null && forwarded.has(spreadVar);
  });
  const roleAttr = explicitAttribute(inner, "role");
  const role = roleAttr === undefined ? "" : roleAttr.value == null ? "" : staticText(roleAttr.value) ?? "?";
  return !setsState && spreadsForwarded && /^(?:button)?$/u.test(role) && isButton(inner, source, cache, seen);
}

function unwrapWrapperFunction(source: SourceCode, init: Node): ESTree.Function | ESTree.ArrowFunctionExpression | null {
  const node = unwrapExpression(init);
  if (node.type === "CallExpression" && WRAPPER_HOC.test(calledName(unwrapExpression(node.callee)) ?? "")) {
    const [first] = node.arguments;
    if (first !== undefined) return unwrapWrapperFunction(source, first);
  }
  return functionNode(node);
}

function forwardedPropsVariables(source: SourceCode, fn: ESTree.Function | ESTree.ArrowFunctionExpression): ReadonlySet<TsVariable> {
  const forwarded = new Set<TsVariable>();
  const [rawParam] = fn.params;
  if (rawParam === undefined) return forwarded;
  const param = rawParam.type === "AssignmentPattern" ? rawParam.left : rawParam;
  const initial = paramVariable(source, param);
  if (initial !== null) forwarded.add(initial);
  if (forwarded.size === 0 || fn.body?.type !== "BlockStatement") return forwarded;
  collectBodyRestVariables(source, fn.body.body, forwarded);
  return forwarded;
}

function paramVariable(source: SourceCode, param: Node): TsVariable | null {
  if (param.type === "Identifier") return variableOf(source, param);
  if (param.type === "ObjectPattern") {
    const rest = param.properties.find((entry) => entry.type === "RestElement");
    return rest?.type === "RestElement" && rest.argument.type === "Identifier" ? variableOf(source, rest.argument) : null;
  }
  return null;
}

function collectBodyRestVariables(source: SourceCode, statements: readonly ESTree.Statement[], forwarded: Set<TsVariable>): void {
  for (const statement of statements) {
    if (statement.type !== "VariableDeclaration") continue;
    for (const declarator of statement.declarations) {
      if (declarator.init === null) continue;
      const initVar = variableOf(source, declarator.init);
      if (initVar === null || !forwarded.has(initVar)) continue;
      const next = paramVariable(source, declarator.id);
      if (next !== null) forwarded.add(next);
    }
  }
}

function returnedExpressions(fn: ESTree.Function | ESTree.ArrowFunctionExpression): readonly Node[] {
  if (fn.body === null) return [];
  if (fn.body.type !== "BlockStatement") return [fn.body];
  const results: Node[] = [];
  const visit = (node: Node): void => {
    if (functionNode(node) !== null) return;
    if (node.type === "ReturnStatement") {
      if (node.argument !== null) results.push(node.argument);
      return;
    }
    forEachOwnAstChild(node, visit);
  };
  visit(fn.body);
  return results;
}

function variableOf(source: SourceCode, node: Node): TsVariable | null {
  const name = unwrapExpression(node);
  return name.type === "Identifier" ? findVariable(source.getScope(name), name.name) : null;
}

function resolve(source: SourceCode, node: Node): Node {
  const value = unwrapExpression(node);
  return value.type === "Identifier" ? unwrapExpression(localValue(source, value) ?? value) : value;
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
      if (id !== undefined) this.#toggles.push({ state: binding.state, id: id === null ? null : this.#textOf(id, given), fromProp: false });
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
    const isToggled = (prop: string, raw: string): boolean =>
      toggled !== undefined && !isForOther && prop.includes(toggled) &&
      (OPEN_PROP.test(prop) || (toggled === "" ? OPEN_PROP_SUFFIX.test(raw) : OPEN_PROP.test(prop.replace(toggled, ""))));
    return props
      .filter((prop) => prop === negated || isToggled(prop.name.toLowerCase(), prop.name))
      .map((state) => ({ state, id: null, fromProp: state === negated ? OPEN_PROP_SUFFIX.test(state.name) : true }));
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

function handlerOf(source: SourceCode, node: Node): ReturnType<typeof functionNode> {
  const value = resolve(source, node);
  const isMemo = value.type === "CallExpression" && reactHook(source, value.callee, "useCallback");
  return functionNode(isMemo && value.arguments[0] !== undefined ? unwrapExpression(value.arguments[0]) : value);
}

function returned(updater: Node): Node | null {
  const body = functionNode(updater)?.body;
  const only = body?.type === "BlockStatement" ? body.body[0] : body;
  const value = only?.type === "ReturnStatement" ? only.argument : only;
  return value == null ? null : unwrapExpression(value);
}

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

function partsOf(node: Condition): { readonly test: Node; readonly views: readonly Node[] } {
  return node.type === "LogicalExpression" ? { test: node.left, views: [node.right] } : { test: node.test, views: [node.consequent, node.alternate] };
}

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

function isSlotted(button: Node): boolean {
  const parent = parentOf(button);
  if (parent?.type === "JSXElement") return effectiveAttribute(parent.openingElement, ["asChild"])?.type === "JSXAttribute";
  const slot = parent === null ? null : parentOf(parent);
  return slot?.type === "JSXAttribute" && slot.name.type === "JSXIdentifier" && TRIGGER_PROP.test(slot.name.name);
}

function isDisabledByState(reader: ToggledCode, button: ESTree.JSXOpeningElement): boolean {
  const disabled = effectiveAttribute(button, ["disabled"]);
  if (disabled?.type !== "JSXAttribute" || disabled.value?.type !== "JSXExpressionContainer") return false;
  const { expression } = disabled.value;
  return reader.changes(expression) && [true, false].some((isOn) => reader.evaluate(expression, isOn) === true);
}

function tooltipAround(button: Node): ESTree.JSXElement | null {
  const parent = parentOf(button);
  return parent?.type === "JSXElement" && parent.openingElement.name.type === "JSXIdentifier" && TOOLTIP_NAME.test(parent.openingElement.name.name) ? parent : null;
}

function isInsideStateCondition(reader: ToggledCode, button: Node, conditions: readonly Condition[]): boolean {
  return conditions.some((condition) => contains(condition, button) && reader.changes(partsOf(condition).test));
}

function hasDynamicPropLabel(source: SourceCode, opening: ESTree.JSXOpeningElement, state: TsVariable): boolean {
  const label = explicitAttribute(opening, "aria-label");
  if (label?.value?.type !== "JSXExpressionContainer") return false;
  const variable = variableOf(source, label.value.expression);
  const stateOwner = state.defs[0]?.node;
  const labelDef = variable?.defs[0];
  return labelDef !== undefined && (labelDef.type === "Parameter" || (stateOwner !== undefined && labelDef.node === stateOwner));
}

function drawsStateVisually(source: SourceCode, reader: ToggledCode, button: ESTree.JSXElement): boolean {
  if (hasRotatingAttribute(source, reader, button.openingElement) && hasIconChild(source, button)) return true;
  const dataSuffixes = stateDrivenDataSuffixes(source, reader, button.openingElement);
  if (dataSuffixes.length > 0 && hasDataDrivenRotation(source, button, dataSuffixes)) return true;
  const onOnlyIcons = new Set<string>();
  const offOnlyIcons = new Set<string>();
  const seen = new Set<Node>();
  if (button.children.some((child) => hasVisualStateNode(source, reader, child, onOnlyIcons, offOnlyIcons, seen))) return true;
  if (onOnlyIcons.size === 0 || offOnlyIcons.size === 0) return false;
  return [...onOnlyIcons].some((icon) => !offOnlyIcons.has(icon)) || [...offOnlyIcons].some((icon) => !onOnlyIcons.has(icon));
}

function hasIconChild(source: SourceCode, button: ESTree.JSXElement): boolean {
  return button.children.some((child) => some(child, (node) => {
    if (node.type !== "JSXElement") return false;
    const { openingElement } = node;
    if (intrinsicTag(openingElement) === "svg") return true;
    const name = source.getText(openingElement.name);
    if (ICON_NAME.test(name)) return true;
    return openingElement.name.type === "JSXIdentifier" && /^[A-Z]/u.test(openingElement.name.name) && node.children.length === 0;
  }));
}

function stateDrivenDataSuffixes(source: SourceCode, reader: ToggledCode, opening: ESTree.JSXOpeningElement): readonly string[] {
  const suffixes: string[] = [];
  for (const entry of opening.attributes) {
    if (entry.type !== "JSXAttribute" || entry.name.type !== "JSXIdentifier" || !entry.name.name.startsWith("data-") || entry.value === null) continue;
    if (isStateDrivenValue(source, reader, entry.value)) suffixes.push(entry.name.name.slice("data-".length));
  }
  return suffixes;
}

function isStateDrivenValue(source: SourceCode, reader: ToggledCode, input: Node, seen = new Set<Node>()): boolean {
  const node = unwrapExpression(input);
  if (node.type === "JSXExpressionContainer") return isStateDrivenValue(source, reader, node.expression, seen);
  if (reader.changes(node)) return true;
  if (node.type === "ConditionalExpression") return reader.changes(node.test);
  if (node.type === "LogicalExpression") return reader.changes(node.left) || isStateDrivenValue(source, reader, node.right, seen);
  if (node.type === "Identifier") {
    const init = localValue(source, node);
    if (init === null || seen.has(init)) return false;
    seen.add(init);
    const result = isStateDrivenValue(source, reader, init, seen);
    seen.delete(init);
    return result;
  }
  return false;
}

function hasDataDrivenRotation(source: SourceCode, button: ESTree.JSXElement, suffixes: readonly string[]): boolean {
  const escaped = suffixes.map((suffix) => suffix.replaceAll(/[.*+?^${}()|[\]\\]/gu, String.raw`\$&`)).join("|");
  const pattern = new RegExp(`(?:^|[\\s"'\`])[^\\s"'\`]*data-\\[?(?:${escaped})(?:[\\]=:]|\\b)[^\\s"'\`]*:[^\\s"'\`]*(?:rotate|scale-[xy]-100)`, "iu");
  return some(button, (node) =>
    node.type === "JSXAttribute" && node.name.type === "JSXIdentifier" &&
    (node.name.name === "className" || node.name.name === "class") && node.value !== null &&
    pattern.test(source.getText(node.value)),
  );
}

function hasVisualStateNode(
  source: SourceCode,
  reader: ToggledCode,
  input: Node,
  onOnlyIcons: Set<string>,
  offOnlyIcons: Set<string>,
  seen: Set<Node>,
): boolean {
  const node = unwrapExpression(input);
  if (node.type === "JSXExpressionContainer") return hasVisualStateNode(source, reader, node.expression, onOnlyIcons, offOnlyIcons, seen);
  if (node.type === "Identifier") return hasVisualStateFromConst(source, reader, node, onOnlyIcons, offOnlyIcons, seen);
  if (node.type === "ConditionalExpression") return hasVisualStateInConditional(source, reader, node, onOnlyIcons, offOnlyIcons, seen);
  if (node.type === "LogicalExpression" && node.operator === "&&") return hasVisualStateInLogical(source, reader, node, onOnlyIcons, offOnlyIcons, seen);
  if (node.type === "JSXElement") return hasVisualStateInElement(source, reader, node, onOnlyIcons, offOnlyIcons, seen);
  if (node.type === "JSXFragment") return node.children.some((child) => hasVisualStateNode(source, reader, child, onOnlyIcons, offOnlyIcons, seen));
  return false;
}

function hasVisualStateFromConst(
  source: SourceCode,
  reader: ToggledCode,
  node: Identifier,
  onOnlyIcons: Set<string>,
  offOnlyIcons: Set<string>,
  seen: Set<Node>,
): boolean {
  const init = localValue(source, node);
  if (init === null || seen.has(init)) return false;
  seen.add(init);
  const found = hasVisualStateNode(source, reader, init, onOnlyIcons, offOnlyIcons, seen);
  seen.delete(init);
  return found;
}

function hasVisualStateInConditional(
  source: SourceCode,
  reader: ToggledCode,
  node: ESTree.ConditionalExpression,
  onOnlyIcons: Set<string>,
  offOnlyIcons: Set<string>,
  seen: Set<Node>,
): boolean {
  if (reader.changes(node.test)) {
    const left = elementSignature(source, node.consequent);
    const right = elementSignature(source, node.alternate);
    if (left !== null && right !== null && left !== right) return true;
  }
  return hasVisualStateNode(source, reader, node.consequent, onOnlyIcons, offOnlyIcons, seen) ||
    hasVisualStateNode(source, reader, node.alternate, onOnlyIcons, offOnlyIcons, seen);
}

function hasVisualStateInLogical(
  source: SourceCode,
  reader: ToggledCode,
  node: ESTree.LogicalExpression,
  onOnlyIcons: Set<string>,
  offOnlyIcons: Set<string>,
  seen: Set<Node>,
): boolean {
  if (reader.changes(node.left)) {
    const sig = elementSignature(source, node.right);
    if (sig !== null) {
      if (reader.evaluate(node.left, true) === true) onOnlyIcons.add(sig);
      if (reader.evaluate(node.left, false) === true) offOnlyIcons.add(sig);
    }
  }
  return hasVisualStateNode(source, reader, node.right, onOnlyIcons, offOnlyIcons, seen);
}

function hasVisualStateInElement(
  source: SourceCode,
  reader: ToggledCode,
  node: ESTree.JSXElement,
  onOnlyIcons: Set<string>,
  offOnlyIcons: Set<string>,
  seen: Set<Node>,
): boolean {
  const { openingElement } = node;
  if (hasSwappedComponentTag(source, reader, openingElement) ||
    hasStateDrivenIconProp(source, reader, openingElement) ||
    hasRotatingAttribute(source, reader, openingElement)) return true;
  return node.children.some((child) => hasVisualStateNode(source, reader, child, onOnlyIcons, offOnlyIcons, seen));
}

function hasSwappedComponentTag(source: SourceCode, reader: ToggledCode, opening: ESTree.JSXOpeningElement): boolean {
  if (opening.name.type !== "JSXIdentifier" || !/^[A-Z]/u.test(opening.name.name)) return false;
  const init = localValue(source, opening.name);
  return init !== null && isSwappedComponentExpr(source, reader, init);
}

function isSwappedComponentExpr(source: SourceCode, reader: ToggledCode, input: Node, seen = new Set<Node>()): boolean {
  const node = unwrapExpression(input);
  if (node.type === "ConditionalExpression") {
    if (reader.changes(node.test) && source.getText(node.consequent) !== source.getText(node.alternate)) return true;
    return isSwappedComponentExpr(source, reader, node.consequent, seen) || isSwappedComponentExpr(source, reader, node.alternate, seen);
  }
  if (node.type === "Identifier") {
    const init = localValue(source, node);
    if (init === null || seen.has(init)) return false;
    seen.add(init);
    const result = isSwappedComponentExpr(source, reader, init, seen);
    seen.delete(init);
    return result;
  }
  return false;
}

function hasRotatingAttribute(source: SourceCode, reader: ToggledCode, opening: ESTree.JSXOpeningElement): boolean {
  return opening.attributes.some((entry) =>
    entry.type === "JSXAttribute" && entry.name.type === "JSXIdentifier" && ROTATION_ATTR.test(entry.name.name) &&
    entry.value !== null && hasStateDrivenRotation(source, reader, entry.value),
  );
}

function hasStateDrivenIconProp(source: SourceCode, reader: ToggledCode, opening: ESTree.JSXOpeningElement): boolean {
  if (!ICON_NAME.test(source.getText(opening.name))) return false;
  return opening.attributes.some((entry) => {
    if (entry.type !== "JSXAttribute" || entry.name.type !== "JSXIdentifier" || !ICON_STATE_PROP.test(entry.name.name) || entry.value === null) return false;
    return some(entry.value, (part) => part.type === "ConditionalExpression" && reader.changes(part.test) &&
      source.getText(part.consequent) !== source.getText(part.alternate));
  });
}

function hasStateDrivenRotation(source: SourceCode, reader: ToggledCode, input: Node, inRotation = false, seen = new Set<Node>()): boolean {
  const node = unwrapExpression(input);
  if (node.type === "JSXExpressionContainer") return hasStateDrivenRotation(source, reader, node.expression, inRotation, seen);
  if (node.type === "Identifier") return hasRotationInConst(source, reader, node, inRotation, seen);
  if (node.type === "ConditionalExpression") return hasRotationInConditional(source, reader, node, inRotation, seen);
  if (node.type === "LogicalExpression" && node.operator === "&&") return hasRotationInLogical(source, reader, node, inRotation, seen);
  if (node.type === "Property") return hasStateDrivenRotation(source, reader, node.value, inRotation || getPropertyName(node) === "rotate", seen);
  if (node.type === "TemplateLiteral") {
    const isRotationTemplate = inRotation || node.quasis.some((quasi) => TEMPLATE_ROTATION_CUE.test(quasi.value.cooked ?? quasi.value.raw));
    return node.expressions.some((expr) => hasStateDrivenRotation(source, reader, expr, isRotationTemplate, seen));
  }
  return forEachOwnAstChild(node, (child) => hasStateDrivenRotation(source, reader, child, inRotation, seen));
}

function hasRotationInConst(source: SourceCode, reader: ToggledCode, node: Identifier, inRotation: boolean, seen: Set<Node>): boolean {
  const init = localValue(source, node);
  if (init === null || seen.has(init)) return false;
  seen.add(init);
  const found = hasStateDrivenRotation(source, reader, init, inRotation, seen);
  seen.delete(init);
  return found;
}

function hasRotationInConditional(source: SourceCode, reader: ToggledCode, node: ESTree.ConditionalExpression, inRotation: boolean, seen: Set<Node>): boolean {
  if (reader.changes(node.test)) {
    const a = source.getText(node.consequent);
    const b = source.getText(node.alternate);
    if (a !== b && (inRotation || ROTATION_CUE.test(a) || ROTATION_CUE.test(b))) return true;
  }
  return hasStateDrivenRotation(source, reader, node.consequent, inRotation, seen) ||
    hasStateDrivenRotation(source, reader, node.alternate, inRotation, seen);
}

function hasRotationInLogical(source: SourceCode, reader: ToggledCode, node: ESTree.LogicalExpression, inRotation: boolean, seen: Set<Node>): boolean {
  if (reader.changes(node.left) && (inRotation || ROTATION_CUE.test(source.getText(node.right)))) return true;
  return hasStateDrivenRotation(source, reader, node.right, inRotation, seen);
}

function elementSignature(source: SourceCode, input: Node, seen = new Set<Node>()): string | null {
  const node = unwrapExpression(input);
  if (node.type === "JSXElement") return source.getText(node.openingElement.name);
  if (node.type === "JSXFragment") {
    const names = node.children.flatMap((child) => {
      const sig = elementSignature(source, child, seen);
      return sig === null ? [] : [sig];
    });
    return names.length > 0 ? names.join(",") : null;
  }
  if (node.type === "JSXExpressionContainer") return elementSignature(source, node.expression, seen);
  if (node.type === "Identifier") {
    const init = localValue(source, node);
    if (init === null || seen.has(init)) return null;
    seen.add(init);
    const result = elementSignature(source, init, seen);
    seen.delete(init);
    return result;
  }
  return null;
}

function isStaticPressedValue(source: SourceCode, input: Node, seen = new Set<Node>()): boolean {
  const node = unwrapExpression(input);
  if (node.type === "Literal" || isNullish(node)) return true;
  if (node.type === "Identifier") {
    const init = localValue(source, node);
    if (init === null || seen.has(init)) return false;
    seen.add(init);
    const result = isStaticPressedValue(source, init, seen);
    seen.delete(init);
    return result;
  }
  return false;
}

type GuardMode = "record" | "ignore";
type EdgeSide = "start" | "end";

interface PeeledExpression {
  readonly node: Node;
  readonly polarity: boolean;
}

interface PeeledStep extends PeeledExpression {
  readonly done: boolean;
}

/** Evaluates whether a button's accessible name (per ACCNAME precedence) changes with its `aria-pressed` expression. */
class PressedEvaluator {
  readonly #source: SourceCode;
  readonly #targets = new Map<string, boolean>();
  readonly #knownConstants = new Map<string, boolean>();
  readonly #varIds = new Map<TsVariable, number>();
  readonly #reading = new Set<Node>();
  readonly #paramArgs = new Map<TsVariable, Node>();
  #nextVarId = 1;
  #branches: readonly [start: number, end: number] = [0, 2];

  constructor(source: SourceCode, pressedExpr: Node, opening: ESTree.JSXOpeningElement) {
    this.#source = source;
    this.#collectDisabledGuards(opening);
    this.#collectTargets(pressedExpr, true, new Set());
  }

  #collectDisabledGuards(opening: ESTree.JSXOpeningElement): void {
    const disabled = explicitAttribute(opening, "disabled");
    if (disabled?.value?.type !== "JSXExpressionContainer") return;
    this.#recordFalseExpr(disabled.value.expression, new Set());
  }

  #recordFalseExpr(input: Node, seen: Set<Node>): void {
    const node = unwrapExpression(input);
    if (node.type === "LogicalExpression" && node.operator === "||") {
      this.#recordFalseExpr(node.left, seen);
      this.#recordFalseExpr(node.right, seen);
      return;
    }
    this.#recordKnownConstant(node, false);
    if (node.type === "Identifier") {
      const init = localValue(this.#source, node);
      if (init !== null && !seen.has(init)) {
        seen.add(init);
        this.#recordFalseExpr(init, seen);
        seen.delete(init);
      }
    }
  }

  hasChangingName(element: ESTree.JSXElement): boolean {
    return ([[0, 1], [1, 2], [0, 2]] as const).some((branches) => {
      this.#branches = branches;
      const on = new Set(this.#accessibleName(element, true));
      const off = new Set(this.#accessibleName(element, false));
      return !on.isSubsetOf(off) && !off.isSubsetOf(on);
    });
  }

  #collectTargets(input: Node, polarity: boolean, seen: Set<Node>): void {
    const { node, polarity: peeled } = this.#peel(input, polarity, "record");
    const key = this.#keyOf(node);
    if (this.#knownConstants.has(key)) return;
    if (!this.#targets.has(key)) this.#targets.set(key, peeled);
    if (node.type === "LogicalExpression" && (node.operator === "&&" || node.operator === "||")) {
      this.#collectTargets(node.left, peeled, seen);
      this.#collectTargets(node.right, peeled, seen);
      return;
    }
    if (node.type === "Identifier") {
      const init = localValue(this.#source, node);
      if (init !== null && !seen.has(init)) {
        seen.add(init);
        this.#collectTargets(init, peeled, seen);
        seen.delete(init);
      }
    }
  }

  #peel(input: Node, initialPolarity: boolean, guardMode: GuardMode = "ignore"): PeeledExpression {
    let cur = unwrapExpression(input);
    let polarity = initialPolarity;
    for (let depth = 0; depth < 8; depth += 1) {
      const next = this.#peelStep(cur, polarity, guardMode);
      if (next === null) break;
      ({ node: cur, polarity } = next);
      if (next.done) break;
    }
    return { node: cur, polarity };
  }

  #peelStep(cur: Node, polarity: boolean, guardMode: GuardMode): PeeledStep | null {
    if (cur.type === "UnaryExpression" && cur.operator === "!") {
      return { node: unwrapExpression(cur.argument), polarity: !polarity, done: false };
    }
    if (cur.type === "CallExpression") return this.#peelBooleanCall(cur, polarity);
    if (cur.type === "ConditionalExpression") return this.#peelBooleanTernary(cur, polarity, guardMode);
    if (cur.type === "BinaryExpression" && EQUALITY.test(cur.operator)) return this.#peelEquality(cur, polarity);
    return null;
  }

  #peelBooleanCall(call: ESTree.CallExpression, polarity: boolean): PeeledStep | null {
    const [only, extra] = call.arguments;
    const isGlobalBoolean = call.callee.type === "Identifier" && call.callee.name === "Boolean" &&
      (variableOf(this.#source, call.callee)?.defs.length ?? 0) === 0;
    return isGlobalBoolean && only !== undefined && extra === undefined
      ? { node: unwrapExpression(only), polarity, done: false }
      : null;
  }

  #peelBooleanTernary(cond: ESTree.ConditionalExpression, polarity: boolean, guardMode: GuardMode): PeeledStep | null {
    const cons = booleanLiteralValue(cond.consequent);
    const alt = booleanLiteralValue(cond.alternate);
    if (cons !== null && alt !== null) {
      return cons === alt ? null : { node: unwrapExpression(cond.test), polarity: cons ? polarity : !polarity, done: false };
    }
    const consStatic = cons !== null || isNullish(cond.consequent);
    const altStatic = alt !== null || isNullish(cond.alternate);
    if (consStatic && !altStatic) {
      if (guardMode === "record" && isNullish(cond.consequent)) this.#recordKnownConstant(cond.test, false);
      return { node: unwrapExpression(cond.alternate), polarity, done: false };
    }
    if (altStatic && !consStatic) {
      if (guardMode === "record" && isNullish(cond.alternate)) this.#recordKnownConstant(cond.test, true);
      return { node: unwrapExpression(cond.consequent), polarity, done: false };
    }
    return null;
  }

  #recordKnownConstant(guard: Node, holds: boolean): void {
    const { node, polarity } = this.#peel(guard, holds);
    const key = this.#keyOf(node);
    if (!this.#knownConstants.has(key)) this.#knownConstants.set(key, polarity);
  }

  #peelEquality(expr: { readonly left: Node; readonly right: Node; readonly operator: string } & Node, polarity: boolean): PeeledStep {
    const leftBool = expr.left.type === "Literal" && typeof expr.left.value === "boolean" ? expr.left.value : null;
    const rightBool = expr.right.type === "Literal" && typeof expr.right.value === "boolean" ? expr.right.value : null;
    if (leftBool === null && rightBool === null) {
      return { node: expr, polarity: expr.operator.startsWith("!") ? !polarity : polarity, done: true };
    }
    const boolVal = leftBool ?? rightBool ?? true;
    const other = leftBool !== null ? expr.right : expr.left;
    const flip = expr.operator.startsWith("!") === boolVal;
    return { node: unwrapExpression(other), polarity: flip ? !polarity : polarity, done: false };
  }

  #keyOf(node: Node): string {
    if (node.type === "BinaryExpression" && EQUALITY.test(node.operator)) {
      const a = this.#canonical(node.left);
      const b = this.#canonical(node.right);
      return a <= b ? `eq(${a},${b})` : `eq(${b},${a})`;
    }
    return this.#canonical(node);
  }

  #canonical(input: Node): string {
    const node = unwrapExpression(input);
    if (node.type === "Identifier") {
      const variable = variableOf(this.#source, node);
      if (variable === null) return `id:${node.name}`;
      let id = this.#varIds.get(variable);
      if (id === undefined) {
        id = this.#nextVarId;
        this.#nextVarId += 1;
        this.#varIds.set(variable, id);
      }
      return `v#${String(id)}`;
    }
    if (node.type === "Literal") return `lit:${typeof node.value}:${String(node.value)}`;
    if (node.type === "MemberExpression") {
      const obj = this.#canonical(node.object);
      if (!node.computed && node.property.type === "Identifier") return `${obj}.${node.property.name}`;
      return `${obj}[${this.#canonical(node.property)}]`;
    }
    if (node.type === "CallExpression") {
      return `${this.#canonical(node.callee)}(${node.arguments.map((arg) => this.#canonical(arg)).join(",")})`;
    }
    return this.#source.getText(node);
  }

  #evaluate(input: Node, isOn: boolean, seen = new Set<Node>()): boolean | null {
    const { node, polarity } = this.#peel(input, true);
    const key = this.#keyOf(node);
    const constant = this.#knownConstants.get(key);
    if (constant !== undefined) return polarity ? constant : !constant;
    const targetPolarity = this.#targets.get(key);
    if (targetPolarity !== undefined) return polarity === targetPolarity ? isOn : !isOn;
    const raw = unwrapExpression(input);
    if (raw.type === "UnaryExpression" && raw.operator === "!") {
      const inner = this.#evaluate(raw.argument, isOn, seen);
      return inner === null ? null : !inner;
    }
    if (raw.type === "LogicalExpression" && (raw.operator === "&&" || raw.operator === "||")) {
      return this.#evaluateLogical(raw, isOn, seen);
    }
    if (raw.type === "Identifier") return this.#evaluateIdentifier(raw, isOn, seen);
    return null;
  }

  #evaluateLogical(node: ESTree.LogicalExpression, isOn: boolean, seen: Set<Node>): boolean | null {
    const decisive = node.operator === "||";
    const left = this.#evaluate(node.left, isOn, seen);
    const right = this.#evaluate(node.right, isOn, seen);
    if (left === decisive || right === decisive) return decisive;
    return left === !decisive && right === !decisive ? !decisive : null;
  }

  #evaluateIdentifier(node: Identifier, isOn: boolean, seen: Set<Node>): boolean | null {
    const variable = variableOf(this.#source, node);
    const bound = variable === null ? undefined : this.#paramArgs.get(variable);
    const next = bound ?? localValue(this.#source, node);
    if (next === null || seen.has(next)) return null;
    seen.add(next);
    const result = this.#evaluate(next, isOn, seen);
    seen.delete(next);
    return result;
  }

  /** ACCNAME 1.2 precedence: aria-label -> visible children -> title fallback. */
  #accessibleName(element: ESTree.JSXElement, isOn: boolean): readonly string[] {
    const opening = element.openingElement;
    const ariaLabel = explicitAttribute(opening, "aria-label");
    if (ariaLabel?.value != null) {
      const words = this.#exprWords(ariaLabel.value, isOn);
      if (words.length > 0) return words;
    }
    const childWords = element.children.flatMap((child) => this.#exprWords(child, isOn));
    if (childWords.length > 0) return childWords;
    const title = explicitAttribute(opening, "title");
    return title?.value == null ? [] : this.#exprWords(title.value, isOn);
  }

  #childElementWords(element: ESTree.JSXElement, isOn: boolean): readonly string[] {
    const opening = element.openingElement;
    if (isHidden(opening, this.#source)) return [];
    const ariaLabel = explicitAttribute(opening, "aria-label");
    if (ariaLabel?.value != null) {
      const words = this.#exprWords(ariaLabel.value, isOn);
      if (words.length > 0) return words;
    }
    if (intrinsicTag(opening) === "img") {
      const alt = explicitAttribute(opening, "alt");
      if (alt?.value != null) {
        const words = this.#exprWords(alt.value, isOn);
        if (words.length > 0) return words;
      }
    }
    const children = element.children.flatMap((child) => this.#exprWords(child, isOn));
    if (children.length > 0) return children;
    return this.#customComponentTextProps(opening, isOn);
  }

  #customComponentTextProps(opening: ESTree.JSXOpeningElement, isOn: boolean): readonly string[] {
    if (opening.name.type !== "JSXIdentifier" || !/^[A-Z]/u.test(opening.name.name) || ICON_NAME.test(opening.name.name)) return [];
    const imported = importedComponent(opening.name, this.#source);
    if (imported !== null && ICON_PACKAGE.test(imported.module)) return [];
    const isI18n = I18N_COMPONENT.test(opening.name.name);
    return opening.attributes.flatMap((entry) => {
      if (entry.type !== "JSXAttribute" || entry.name.type !== "JSXIdentifier" || entry.value === null) return [];
      const isTextProp = TEXT_CARRYING_PROP.test(entry.name.name) || (isI18n && I18N_ID_PROP.test(entry.name.name));
      return isTextProp ? this.#exprWords(entry.value, isOn) : [];
    });
  }

  #exprWords(input: Node, isOn: boolean): readonly string[] {
    const node = unwrapExpression(input);
    if (isNullish(node)) return [];
    if (node.type === "JSXText") return wordList(node.value.trim());
    if (node.type === "TemplateLiteral") return this.#templateWords(node, isOn);
    const text = staticText(node);
    if (text !== null) return wordList(text);
    if (node.type === "JSXElement") return this.#childElementWords(node, isOn);
    if (node.type === "JSXFragment") return node.children.flatMap((child) => this.#exprWords(child, isOn));
    if (node.type === "JSXExpressionContainer") return this.#exprWords(node.expression, isOn);
    if (node.type === "ConditionalExpression" || (node.type === "LogicalExpression" && node.operator === "&&")) {
      return this.#conditionWords(node, isOn);
    }
    if (node.type === "Identifier") return this.#identifierWords(node, isOn);
    if (node.type === "MemberExpression") return this.#memberWords(node, isOn);
    if (node.type === "CallExpression") return this.#callWords(node, isOn);
    const words: string[] = [];
    forEachValue(node, (child) => {
      words.push(...this.#exprWords(child, isOn));
    });
    return words;
  }

  #templateWords(node: ESTree.TemplateLiteral, isOn: boolean): readonly string[] {
    const tokens: string[] = [];
    const parts: string[] = [];
    const flush = (): void => {
      const cleaned = parts.join("").replaceAll(EDGE_PUNCTUATION, "");
      if (WORD.test(cleaned)) tokens.push(cleaned);
      parts.length = 0;
    };
    node.quasis.forEach((quasi, index) => {
      const raw = quasi.value.cooked ?? quasi.value.raw;
      if (BOUNDARY_START.test(raw)) flush();
      parts.push(raw);
      if (BOUNDARY_END.test(raw)) flush();
      const expr = node.expressions[index];
      if (expr === undefined) return;
      if (this.#hasEdgeBoundary(expr, isOn, "start")) flush();
      const exprText = this.#exprWords(expr, isOn).join(" ");
      if (exprText !== "") parts.push(exprText);
      if (this.#hasEdgeBoundary(expr, isOn, "end")) flush();
    });
    flush();
    return tokens;
  }

  #hasEdgeBoundary(input: Node, isOn: boolean, edge: EdgeSide): boolean {
    const node = unwrapExpression(input);
    const pattern = edge === "start" ? BOUNDARY_START : BOUNDARY_END;
    if (node.type === "Literal") return typeof node.value === "string" && pattern.test(node.value);
    if (node.type === "TemplateLiteral") return this.#templateHasEdgeBoundary(node, isOn, edge);
    if (node.type === "ConditionalExpression" || (node.type === "LogicalExpression" && node.operator === "&&")) {
      return this.#conditionBranches(node, isOn).some((view) => this.#hasEdgeBoundary(view, isOn, edge));
    }
    if (node.type === "Identifier") {
      const init = localValue(this.#source, node);
      if (init === null || this.#reading.has(init)) return false;
      this.#reading.add(init);
      const found = this.#hasEdgeBoundary(init, isOn, edge);
      this.#reading.delete(init);
      return found;
    }
    return false;
  }

  #templateHasEdgeBoundary(node: ESTree.TemplateLiteral, isOn: boolean, edge: EdgeSide): boolean {
    const pattern = edge === "start" ? BOUNDARY_START : BOUNDARY_END;
    const quasi = edge === "start" ? node.quasis[0] : node.quasis.at(-1);
    const text = quasi?.value.cooked ?? quasi?.value.raw ?? "";
    if (text !== "") return pattern.test(text);
    const expr = edge === "start" ? node.expressions[0] : node.expressions.at(-1);
    return expr !== undefined && this.#hasEdgeBoundary(expr, isOn, edge);
  }

  #conditionBranches(node: Condition, isOn: boolean): readonly Node[] {
    const { test, views } = partsOf(node);
    const holds = this.#evaluate(test, isOn);
    const unrelated = this.#evaluate(test, true) === null && this.#evaluate(test, false) === null;
    const first = holds ?? this.#evaluate(test, !isOn) === false ? 0 : 1;
    return unrelated ? views.slice(...this.#branches) : views.slice(first, first + 1);
  }

  #conditionWords(node: Condition, isOn: boolean): readonly string[] {
    return this.#conditionBranches(node, isOn).flatMap((view) => this.#exprWords(view, isOn));
  }

  #identifierWords(node: Identifier, isOn: boolean): readonly string[] {
    const variable = variableOf(this.#source, node);
    const bound = variable === null ? undefined : this.#paramArgs.get(variable);
    if (bound !== undefined && !this.#reading.has(bound)) {
      this.#reading.add(bound);
      const words = this.#exprWords(bound, isOn);
      this.#reading.delete(bound);
      return words;
    }
    const init = localValue(this.#source, node);
    if (init !== null && handlerOf(this.#source, node) === null && !this.#reading.has(init)) {
      this.#reading.add(init);
      const words = this.#exprWords(init, isOn);
      this.#reading.delete(init);
      return words;
    }
    const destructured = this.#destructuredWords(node, isOn);
    if (destructured !== null) return destructured;
    return [this.#source.getText(node)];
  }

  #destructuredWords(node: Identifier, isOn: boolean): readonly string[] | null {
    const binding = destructuredPropertyBinding(this.#source, node);
    if (binding === null || this.#reading.has(binding.init)) return null;
    this.#reading.add(binding.init);
    const words = this.#propertyFromExpr(binding.init, binding.key, isOn);
    this.#reading.delete(binding.init);
    return words;
  }

  #propertyFromExpr(input: Node, key: string, isOn: boolean): readonly string[] | null {
    const node = unwrapExpression(input);
    if (node.type === "ConditionalExpression") {
      const { test, views } = partsOf(node);
      const holds = this.#evaluate(test, isOn);
      const unrelated = this.#evaluate(test, true) === null && this.#evaluate(test, false) === null;
      const first = holds ?? this.#evaluate(test, !isOn) === false ? 0 : 1;
      const shown = unrelated ? views.slice(...this.#branches) : views.slice(first, first + 1);
      const parts = shown.map((view) => this.#propertyFromExpr(view, key, isOn));
      return parts.some((part) => part === null) ? null : parts.flatMap((part) => part ?? []);
    }
    if (node.type === "ObjectExpression") {
      const prop = node.properties.findLast((entry) => entry.type === "Property" && getPropertyName(entry) === key);
      return prop?.type === "Property" ? this.#exprWords(prop.value, isOn) : null;
    }
    if (node.type === "Identifier") {
      const init = localValue(this.#source, node);
      if (init === null || this.#reading.has(init)) return null;
      this.#reading.add(init);
      const result = this.#propertyFromExpr(init, key, isOn);
      this.#reading.delete(init);
      return result;
    }
    return null;
  }

  #memberWords(node: ESTree.MemberExpression, isOn: boolean): readonly string[] {
    const objWords = this.#exprWords(node.object, isOn);
    return node.computed
      ? [...objWords, ...this.#exprWords(node.property, isOn)]
      : [...objWords, `.${getPropertyName(node) ?? ""}`];
  }

  #callWords(node: ESTree.CallExpression, isOn: boolean): readonly string[] {
    if (node.callee.type === "Identifier") {
      const fn = handlerOf(this.#source, node.callee);
      if (fn?.body != null && !this.#reading.has(fn)) {
        return this.#localCallWords(fn, node.arguments, isOn);
      }
    }
    const calleeWords = node.callee.type === "Identifier" ? [node.callee.name] : this.#exprWords(node.callee, isOn);
    return [...calleeWords, ...node.arguments.flatMap((arg) => this.#exprWords(arg, isOn))];
  }

  #localCallWords(fn: ESTree.Function | ESTree.ArrowFunctionExpression, args: readonly Node[], isOn: boolean): readonly string[] {
    const saved = new Map<TsVariable, Node | undefined>();
    fn.params.forEach((rawParam, index) => {
      const param = rawParam.type === "AssignmentPattern" ? rawParam.left : rawParam;
      const arg = args[index];
      const variable = param.type === "Identifier" ? variableOf(this.#source, param) : null;
      if (variable === null || arg === undefined) return;
      saved.set(variable, this.#paramArgs.get(variable));
      this.#paramArgs.set(variable, arg);
    });
    this.#reading.add(fn);
    const words = fn.body?.type === "BlockStatement"
      ? this.#blockWords(fn.body.body, isOn) ?? []
      : fn.body == null ? [] : this.#exprWords(fn.body, isOn);
    this.#reading.delete(fn);
    saved.forEach((previous, variable) => {
      if (previous === undefined) this.#paramArgs.delete(variable);
      else this.#paramArgs.set(variable, previous);
    });
    return words;
  }

  #blockWords(statements: readonly ESTree.Statement[], isOn: boolean): readonly string[] | null {
    for (const statement of statements) {
      const result = this.#statementWords(statement, isOn);
      if (result !== null) return result;
    }
    return null;
  }

  #statementWords(statement: ESTree.Statement, isOn: boolean): readonly string[] | null {
    if (statement.type === "ReturnStatement") return statement.argument === null ? [] : this.#exprWords(statement.argument, isOn);
    if (statement.type === "BlockStatement") return this.#blockWords(statement.body, isOn);
    if (statement.type === "IfStatement") return this.#ifStatementWords(statement, isOn);
    return null;
  }

  #ifStatementWords(statement: ESTree.IfStatement, isOn: boolean): readonly string[] | null {
    const holds = this.#evaluate(statement.test, isOn);
    if (holds === true) return this.#statementWords(statement.consequent, isOn);
    if (holds === false) return statement.alternate === null ? null : this.#statementWords(statement.alternate, isOn);
    const [start] = this.#branches;
    if (start === 0) return this.#statementWords(statement.consequent, isOn);
    return statement.alternate === null ? null : this.#statementWords(statement.alternate, isOn);
  }
}

function booleanLiteralValue(node: Node): boolean | null {
  const unwrapped = unwrapExpression(node);
  if (unwrapped.type !== "Literal") return null;
  if (typeof unwrapped.value === "boolean") return unwrapped.value;
  if (unwrapped.value === "true") return true;
  if (unwrapped.value === "false") return false;
  return null;
}

interface DestructuredPropertyBinding {
  readonly init: Node;
  readonly key: string;
}

function destructuredPropertyBinding(source: SourceCode, id: Identifier): DestructuredPropertyBinding | null {
  const variable = variableOf(source, id);
  if (variable === null || variable.defs.length !== 1 || !stableValueBinding(variable)) return null;
  const [definition] = variable.defs;
  const declarator = definition?.type === "Variable" ? definition.node : null;
  if (declarator?.type !== "VariableDeclarator" || declarator.id.type !== "ObjectPattern" || declarator.init === null) return null;
  for (const entry of declarator.id.properties) {
    if (entry.type !== "Property") continue;
    const target = entry.value.type === "AssignmentPattern" ? entry.value.left : entry.value;
    const key = getPropertyName(entry);
    if (target.type === "Identifier" && target.name === id.name && key !== null) return { init: declarator.init, key };
  }
  return null;
}

function wordList(text: string): readonly string[] {
  const cleaned = text.replaceAll(EDGE_PUNCTUATION, "");
  return WORD.test(cleaned) ? [cleaned] : [];
}

export default defineRule({
  meta: {
    type: "problem",
    docs: { description: "Require a button that shows and hides content to expose its state.", url: docsUrl(NAME) },
    schema: [],
    messages: {
      missingState:
        "This button shows and hides content, but a screen reader announces it the same way in both states. Give it `aria-expanded`, with a value that is true while the content is shown. If it selects something or turns a mode on and off instead, use `aria-pressed`.",
      changingLabelWithPressed:
        "This toggle button sets `aria-pressed` and also changes its accessible name between states, so a screen reader announces contradictory state (such as \"Unmute, pressed\" or \"Hide, pressed\"). Keep a constant accessible name alongside `aria-pressed`, or use `aria-expanded` (or drop `aria-pressed`) when the label names the next action.",
    },
  },
  createOnce(context) {
    let buttons: ESTree.JSXElement[] = [];
    let pressedElements: ESTree.JSXElement[] = [];
    let conditions: Condition[] = [];
    let wrapperCache = new Map<TsVariable, boolean>();

    function check(node: ESTree.JSXElement): void {
      const source = context.sourceCode;
      const opening = node.openingElement;
      const click = effectiveAttribute(opening, ["onClick"]);
      if (click?.type !== "JSXAttribute" || click.value?.type !== "JSXExpressionContainer" || effectiveAttribute(opening, STATE_ATTRIBUTES) !== undefined ||
        !/^(?:button)?$/u.test(attributeText(opening, "role") ?? "?") || isHidden(opening, source) || hasHiddenAncestor(node, source) || isSlotted(node)) return;
      const isSilent = new ToggleFinder(source).find(click.value.expression).some((toggle) => {
        const reader = new StateReader(source, toggle);
        const revealsState = hidesContent(source, reader, node, conditions, buttons) ||
          (toggle.fromProp && !isInsideStateCondition(reader, node, conditions) &&
            !hasDynamicPropLabel(source, opening, toggle.state) && drawsStateVisually(source, reader, node));
        return !isDisabledByState(reader, opening) && revealsState && !reader.changesName(tooltipAround(node) ?? node);
      });
      if (isSilent) context.report({ node: opening, messageId: "missingState" });
    }

    function checkPressed(node: ESTree.JSXElement): void {
      const source = context.sourceCode;
      const opening = node.openingElement;
      const pressed = explicitAttribute(opening, "aria-pressed");
      if (pressed?.value?.type !== "JSXExpressionContainer" ||
        isStaticPressedValue(source, pressed.value.expression) ||
        explicitAttribute(opening, "aria-labelledby") !== undefined ||
        NON_BUTTON_PRESSED_ROLE.test(attributeText(opening, "role") ?? "") ||
        isHidden(opening, source) || hasHiddenAncestor(node, source)) return;
      if (new PressedEvaluator(source, pressed.value.expression, opening).hasChangingName(node)) {
        context.report({ node: opening, messageId: "changingLabelWithPressed" });
      }
    }

    return {
      before() {
        if (!/\bonClick\b|\baria-pressed\b/u.test(context.sourceCode.text) || !isProductCode(context)) return false;
        buttons = [];
        pressedElements = [];
        conditions = [];
        wrapperCache = new Map();
        return true;
      },
      JSXElement(node) {
        if (isButton(node.openingElement, context.sourceCode, wrapperCache)) buttons.push(node);
        if (explicitAttribute(node.openingElement, "aria-pressed") !== undefined) pressedElements.push(node);
      },
      ConditionalExpression(node) {
        conditions.push(node);
      },
      LogicalExpression(node) {
        if (node.operator === "&&") conditions.push(node);
      },
      "Program:exit"() {
        buttons.forEach(check);
        pressedElements.forEach(checkPressed);
      },
    };
  },
});
