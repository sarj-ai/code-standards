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
const LISTENER = /^(?:add|use)EventListener$/u;
const ARROW = /^Arrow(?:Left|Right|Up|Down)$/u;
const KEY_HOOK = /^use\w*(?:Arrow|Focus(?!Trap)|[kK]ey|(?<!^use)Navigation|Roving|Tabs)/u;
const KEY_WRAPPER = /^(?:Composite|FloatingList|FocusGroup|FocusZone|KeyboardNav\w*|Roving\w*|Slot)$/u;
// The parts of an event that tell which key it was.
const KEY_SOURCE = /^(?:key|code|keyCode|which|nativeEvent)$/u;
const EQUALITY = /^[!=]==?$/u;

const ITEM_ROLES = { menu: /^menuitem(?:checkbox|radio)?$/u, tablist: /^tab$/u } as const;
type Composite = keyof typeof ITEM_ROLES;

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

// Whether these items are buttons of this file that a user can move between.
function areOwnItems(items: readonly ESTree.JSXElement[], group: ESTree.JSXElement, role: Composite): boolean {
  const [first] = items;
  if (first === undefined || items.length === 1 && enclosingFunction(first) === enclosingFunction(group)) return false;
  const areLinks = items.some((item) => valuesOf(item, /^href$/u).length > 0);
  return !(areLinks && role === "tablist") && (areLinks || items.some((item) => valuesOf(item, PRESS_HANDLER).length > 0)) &&
    items.every((item) => !hasSpread(item) && (tagOf(item) !== null || isButtonOrLink(item)));
}

function isButtonOrLink({ openingElement: { name } }: ESTree.JSXElement): boolean {
  return name.type === "JSXIdentifier" && (BUTTON.test(name.name) || LINK.test(name.name));
}

function isWritten(node: Node | null): boolean {
  return node === null || node.type === "Literal" && typeof node.value === "string";
}

// Whether a part of a key event does more than being compared with written keys.
function isHandedOn(event: Node): boolean {
  const member = parentOf(event);
  if (member?.type !== "MemberExpression") return true;
  if (!KEY_SOURCE.test(calledName(member) ?? "key")) return false;
  const use = parentOf(outerExpression(member));
  if (use?.type === "BinaryExpression" && EQUALITY.test(use.operator)) return ![use.left, use.right].some(isWritten);
  if (use?.type === "SwitchStatement") return !use.cases.every((option) => isWritten(option.test));
  const list = use?.type === "CallExpression" && calledName(use.callee) === "includes" && use.callee.type === "MemberExpression" ? use.callee.object : null;
  return list?.type !== "ArrayExpression" || !list.elements.every(isWritten);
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
    if (tagOf(group) === null || hasSpread(group) || isHidden(group.openingElement, this.#source) || hasHiddenAncestor(group, this.#source) || isPassedAsProp(group, this.#source) || this.#sharesRef(group)) return false;
    const around: ESTree.JSXElement[] = [];
    for (let parent = parentOf(group); parent !== null; parent = parentOf(parent)) if (parent.type === "JSXElement") around.push(parent);
    if (around[0] !== undefined && valuesOf(around[0], /^asChild$/u).length > 0) return false;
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
    if (ref === undefined || this.#functions.functionOf(ref) !== null) return false;
    const init = ref.type === "Identifier" ? localValue(this.#source, ref) : null;
    if (init?.type !== "CallExpression" || calledName(init.callee) !== "useRef") return true;
    return this.#functions.variable(ref)?.references.some(({ identifier }) => {
      const parent = parentOf(identifier);
      const use = parent?.type === "MemberExpression" ? parentOf(parent) : parent;
      return use?.type === "CallExpression" || use?.type === "Property";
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
    if (event === undefined) return false;
    const variable = this.#source.getDeclaredVariables(fn).find(({ identifiers }) => identifiers.some((identifier) => identifier === event));
    return variable?.references.some(({ identifier }) => isHandedOn(identifier)) !== false;
  }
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
