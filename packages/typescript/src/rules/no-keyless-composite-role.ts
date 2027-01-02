/**
 * @fileoverview no-keyless-composite-role — a tablist or a menu without arrow keys promises a screen reader something that doesn't work.
 */

import { defineRule, type ESTree, type Node, type SourceCode } from "../types.js";
import { outerExpression, parentOf } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { hasHiddenAncestor, hasSpread, isHidden, isPassedAsProp, staticText, tagOf } from "../utils/jsx-accessibility.js";
import { enclosingFunction, localValue } from "../utils/stable-value-binding.js";
import { calledName, isProductCode, ServerReadTrace, some, someValue } from "./_server-reads.js";

const NAME = "no-keyless-composite-role";
const CANDIDATE = /role=\{?["'`](?:menu|tablist)["'`]/u;
// A shared button draws one button, so it can't move the focus to the next one.
const BUTTON = /(?:Button|Press)$/u;
const LINK = /^Link$/u;
const PRESS_HANDLER = /^on(?:Click|MouseDown|PointerDown|Press|Select|Tap)$/u;
const KEY_HANDLER = /^onKey(?:Down|Up|Press)(?:Capture)?$/u;
const LISTENER = /^(?:addEventListener|use\w*Event(?:Listener)?)$/u;
const ARROW = /^Arrow(?:Left|Right|Up|Down)$/u;
const KEY_HOOK = /^use\w*(?:Arrow|Focus(?!Trap)|[kK]ey|(?<!^use)Navigation|Roving|Tabs)/u;
const KEY_WRAPPER = /^(?:Composite|FloatingList|FocusGroup|FocusZone|KeyboardNav\w*|Roving\w*|Slot)$/u;
// The parts of an event that tell which key it was.
const KEY_SOURCE = /^(?:key|code|keyCode|which|nativeEvent)$/u;
const ARROW_CODE = /^(?:37|38|39|40)$/u;
const EQUALITY = /^[!=]==?$/u;

const ITEM_ROLES = { menu: /^menuitem(?:checkbox|radio)?$/u, tablist: /^tab$/u } as const;
type Composite = keyof typeof ITEM_ROLES;

function isCustomElement(element: ESTree.JSXElement): boolean {
  return tagOf(element)?.includes("-") === true;
}

function isNative(element: ESTree.JSXElement): boolean {
  return tagOf(element) !== null && !isCustomElement(element);
}

function valuesOf({ openingElement }: ESTree.JSXElement, name: RegExp): readonly Node[] {
  return openingElement.attributes.flatMap((entry) => {
    if (entry.type !== "JSXAttribute" || entry.name.type !== "JSXIdentifier" || !name.test(entry.name.name)) return [];
    return [entry.value?.type === "JSXExpressionContainer" ? entry.value.expression : entry.value ?? entry];
  });
}

function roleOf(element: ESTree.JSXElement): string {
  const [role] = valuesOf(element, /^role$/u);
  return role === undefined ? "" : staticText(role) ?? "";
}

function compositeRole(element: ESTree.JSXElement): Composite | null {
  const role = roleOf(element);
  return role === "menu" || role === "tablist" ? role : null;
}

function isWritten(node: Node | null): boolean {
  return node === null || node.type === "Literal" && (typeof node.value === "string" || typeof node.value === "number" && !ARROW_CODE.test(String(node.value)));
}

// Whether the key does more than being compared with written keys.
function isKeyHandedOn(key: Node): boolean {
  const use = parentOf(outerExpression(key));
  if (use?.type === "BinaryExpression" && EQUALITY.test(use.operator)) return ![use.left, use.right].some(isWritten);
  if (use?.type === "SwitchStatement") return !use.cases.every((option) => isWritten(option.test));
  const list = use?.type === "CallExpression" && calledName(use.callee) === "includes" && use.callee.type === "MemberExpression" ? use.callee.object : null;
  return list?.type !== "ArrayExpression" || !list.elements.every(isWritten);
}

function isEventHandedOn(event: Node): boolean {
  const member = parentOf(event);
  return member?.type !== "MemberExpression" || KEY_SOURCE.test(calledName(member) ?? "key") && isKeyHandedOn(member);
}

// Whether an element is only read or tested here, and not given to code that could add the keys.
function isOnlyRead(element: Node): boolean {
  const node = outerExpression(element);
  const use = parentOf(node);
  return use?.type === "MemberExpression" && use.object === node || use?.type === "LogicalExpression" && use.left === node ||
    use?.type === "UnaryExpression" || use?.type === "BinaryExpression" || use?.type === "IfStatement";
}

class KeyboardReader {
  readonly #source: SourceCode;
  readonly #functions: ServerReadTrace;
  #fileHandlesArrows: boolean | null = null;

  constructor(source: SourceCode) {
    this.#source = source;
    this.#functions = new ServerReadTrace(source, null, null, null);
  }

  isKeyless(group: ESTree.JSXElement, role: Composite): boolean {
    if (!isNative(group) || hasSpread(group) || isHidden(group.openingElement, this.#source) || hasHiddenAncestor(group, this.#source) || isPassedAsProp(group, this.#source) || this.#sharesRef(group)) return false;
    const around: ESTree.JSXElement[] = [];
    for (let parent = parentOf(group); parent !== null; parent = parentOf(parent)) if (parent.type === "JSXElement") around.push(parent);
    if (around.some(isCustomElement) || around[0] !== undefined && valuesOf(around[0], /^asChild$/u).length > 0) return false;
    const inside = this.#elementsIn(group);
    const items = inside.filter((element) => ITEM_ROLES[role].test(roleOf(element)));
    const handlers = [...around, ...inside].flatMap((element) => valuesOf(element, KEY_HANDLER));
    if (!areOwnItems(items, group, role) || handlers.some((handler) => this.#mayMove(handler))) return false;
    this.#fileHandlesArrows ??= some(this.#source.ast, (node) => this.#handlesArrows(node));
    return !this.#fileHandlesArrows;
  }

  #elementsIn(code: Node, seen = new Set<Node>()): readonly ESTree.JSXElement[] {
    const found: ESTree.JSXElement[] = [];
    someValue(code, (node) => {
      if (node.type === "JSXElement") found.push(node);
      const name = node.type === "JSXElement" ? node.openingElement.name : node;
      const value = name.type === "Identifier" || name.type === "JSXIdentifier" && node.type === "JSXElement" ? localValue(this.#source, name) : null;
      if (value === null || seen.has(value)) return false;
      seen.add(value);
      found.push(...this.#elementsIn(value, seen));
      return false;
    });
    return found;
  }

  // Whether code that we can't see gets the element, and could add the keys to it.
  #sharesRef(group: ESTree.JSXElement): boolean {
    const [ref] = valuesOf(group, /^ref$/u);
    if (ref === undefined) return false;
    const callback = this.#functions.functionOf(ref);
    if (callback !== null) return this.#referencesTo(callback.params[0]).some((element) => !isOnlyRead(element));
    const init = ref.type === "Identifier" ? localValue(this.#source, ref) : null;
    if (init?.type !== "CallExpression" || calledName(init.callee) !== "useRef") return true;
    return this.#functions.variable(ref)?.references.some(({ identifier }) => {
      const use = parentOf(identifier);
      if (use?.type === "MemberExpression") return !isOnlyRead(use);
      return use?.type !== "VariableDeclarator" && !(use?.type === "JSXExpressionContainer" && identifier === ref);
    }) === true;
  }

  #handlesArrows(node: Node): boolean {
    switch (node.type) {
      case "Literal":
        // `<Icon name="ArrowLeft" />` is a picture.
        return typeof node.value === "string" && ARROW.test(node.value) && parentOf(node)?.type !== "JSXAttribute";
      case "Property":
        return !node.shorthand && node.key.type === "Identifier" && ARROW.test(node.key.name);
      case "JSXIdentifier":
        return KEY_WRAPPER.test(node.name);
      case "CallExpression": {
        const name = calledName(node.callee) ?? "";
        if (!LISTENER.test(name)) return KEY_HOOK.test(name);
        const index = node.arguments.findIndex((argument) => staticText(argument)?.startsWith("key") === true);
        const handler = node.arguments[index + 1];
        return index !== -1 && handler !== undefined && this.#mayMove(handler);
      }
      default:
        return false;
    }
  }

  // Whether a key handler is unknown here, or passes the key on to something that is.
  #mayMove(handler: Node): boolean {
    const fn = this.#functions.functionOf(handler);
    if (fn === null) return true;
    const [event] = fn.params;
    if (event?.type !== "ObjectPattern") return event !== undefined && (event.type !== "Identifier" || this.#referencesTo(event).some(isEventHandedOn));
    return event.properties.some((property) => property.type === "RestElement" ||
      property.key.type === "Identifier" && KEY_SOURCE.test(property.key.name) && this.#referencesTo(property.value).some(isKeyHandedOn));
  }

  #referencesTo(parameter: Node | undefined): readonly Node[] {
    return parameter === undefined ? [] : this.#functions.variable(parameter)?.references.map(({ identifier }) => identifier) ?? [];
  }
}

// Whether these items are buttons of this file that a user can move between.
function areOwnItems(items: readonly ESTree.JSXElement[], group: ESTree.JSXElement, role: Composite): boolean {
  const [first] = items;
  if (first === undefined || items.length === 1 && enclosingFunction(first) === enclosingFunction(group)) return false;
  const areLinks = items.some((item) => valuesOf(item, /^href$/u).length > 0);
  return !(areLinks && role === "tablist") && (areLinks || items.some((item) => valuesOf(item, PRESS_HANDLER).length > 0)) &&
    items.every((item) => !hasSpread(item) && (isNative(item) || isButtonOrLink(item)));
}

function isButtonOrLink({ openingElement: { name } }: ESTree.JSXElement): boolean {
  return name.type === "JSXIdentifier" && (BUTTON.test(name.name) || LINK.test(name.name));
}

export default defineRule({
  meta: {
    type: "problem",
    docs: { description: "Disallow the roles `tablist` and `menu` on elements without arrow keys.", url: docsUrl(NAME) },
    schema: [],
    messages: {
      tablist:
        "This `role=\"tablist\"` promises arrow keys, but nothing here handles them, so a screen reader announces tabs that don't work like tabs. For a filter, drop the tab roles and use buttons with `aria-pressed` in a `<fieldset aria-label>`. For real tabs, use a Tabs component that handles the keys.",
      menu:
        "This `role=\"menu\"` promises arrow keys, but nothing here handles them, so a screen reader announces a menu that doesn't work like one. Use a DropdownMenu that handles the keys, or drop the menu roles and the button's `aria-haspopup`, and keep a list of buttons or links.",
    },
  },
  createOnce(context) {
    let reader: KeyboardReader | null = null;

    return {
      before() {
        if (!CANDIDATE.test(context.sourceCode.text) || !isProductCode(context)) return false;
        reader = new KeyboardReader(context.sourceCode);
        return true;
      },
      JSXElement(node) {
        const role = compositeRole(node);
        if (role !== null && reader?.isKeyless(node, role) === true) context.report({ node: node.openingElement, messageId: role });
      },
    };
  },
});
