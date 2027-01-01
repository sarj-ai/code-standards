/**
 * @fileoverview require-dialog-role — a panel on a full-screen backdrop that closes on a click must say that it is a dialog.
 */

import { defineRule, type ESTree, type Node, type SourceCode } from "../types.js";
import { parentOf, unwrapChain, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { staticText } from "../utils/jsx-accessibility.js";
import { localValue, stableConstInitializer } from "../utils/stable-value-binding.js";
import { classTokens, isClassCompositorCall } from "../utils/tailwind.js";
import { calledName, functionNode, isProductCode, ServerReadTrace, some, someValue, words } from "./_server-reads.js";

const NAME = "require-dialog-role";
const PRESS_HANDLERS: readonly string[] = ["onClick", "onMouseDown", "onPointerDown"];
const MOTION = /^(?:motion|m)$/u;
const INTRINSIC = /^[a-z]/u;
/** Nothing in an enlarged picture takes the focus. An `img` has no children, so it is no panel anyway. */
const MEDIA = /^(?:canvas|picture|svg|video)$/u;
const BUTTON = /^(?:b|\w*B)utton$/u;
const DIALOG = /dialog/iu;
/** Roles that tell what the panel is. */
const PANEL_ROLE = /\b(?:dialog|alertdialog|menu|listbox)\b/u;
/** A panel with one of these is no dialog: a notice, a hint or a list. */
const OTHER_ROLE = /^(?:alert|grid|log|progressbar|status|toolbar|tooltip|tree)$/u;
const SLOT_PROP = /^(?:render|as)$/u;
const CLOSING_WORD = /\b(?:close|dismiss|cancel|hide)\b|^on toggle$/u;
const SETTER = /^set[A-Z]|[oO]pen|Change$/u;
const EQUALITY = /^[!=]==?$/u;
const TINT_CLASS = /^(?:bg-(?!transparent$)|backdrop-blur)/u;
const TINT_STYLE = /background|backdrop/iu;
/** On some screens the element is hidden or is a part of the page, as a sidebar is. */
const RESPONSIVE = /^(?:max-)?(?:sm|md|lg|xl|2xl):(?:hidden|static|sticky|relative|invisible)$/u;

interface ScrimAndPanel {
  readonly scrim: ESTree.JSXElement;
  readonly panel: ESTree.JSXElement;
}

/** The tag of a native element or of its `motion` version; null for any other component. */
function tagOf({ openingElement: { name } }: ESTree.JSXElement): string | null {
  if (name.type === "JSXIdentifier") return INTRINSIC.test(name.name) ? name.name : null;
  return name.type === "JSXMemberExpression" && name.object.type === "JSXIdentifier" && MOTION.test(name.object.name) ? name.property.name : null;
}

/** An attribute that is written out, also when a spread follows it. */
function attribute({ openingElement }: ESTree.JSXElement, name: string): ESTree.JSXAttribute | null {
  const found = openingElement.attributes.findLast((entry) => entry.type === "JSXAttribute" && entry.name.type === "JSXIdentifier" && entry.name.name === name);
  return found?.type === "JSXAttribute" ? found : null;
}

function valueOf(element: ESTree.JSXElement, name: string): Node | null {
  const value = attribute(element, name)?.value ?? null;
  return value?.type === "JSXExpressionContainer" ? value.expression : value;
}

function pressHandlers(element: ESTree.JSXElement): readonly Node[] {
  return PRESS_HANDLERS.flatMap((name) => valueOf(element, name) ?? []);
}

/** What these children draw, through fragments, conditions and `AnimatePresence`. */
function drawn(children: readonly Node[]): readonly Node[] {
  return children.flatMap((child) => {
    const node = unwrapExpression(child);
    switch (node.type) {
      case "JSXExpressionContainer":
        return drawn([node.expression]);
      case "JSXFragment":
        return drawn(node.children);
      case "LogicalExpression":
        return drawn([node.right]);
      case "ConditionalExpression":
        return drawn([node.consequent, node.alternate]);
      case "JSXElement":
        return node.openingElement.name.type === "JSXIdentifier" && node.openingElement.name.name === "AnimatePresence" ? drawn(node.children) : [node];
      default:
        return (node.type === "JSXText" ? node.value : staticText(node))?.trim() === "" ? [] : [node];
    }
  });
}

/** A native element without a spread, which could bring the role. */
function isPlain(node: ESTree.JSXElement): boolean {
  return tagOf(node) !== null && !hasSpread(node);
}

function hasSpread({ openingElement }: ESTree.JSXElement): boolean {
  return openingElement.attributes.some((entry) => entry.type === "JSXSpreadAttribute");
}

/** A native or a shared button. */
function isButton({ openingElement: { name } }: ESTree.JSXElement): boolean {
  return name.type === "JSXIdentifier" && BUTTON.test(name.name);
}

function isPanel(node: ESTree.JSXElement): boolean {
  return isPlain(node) && !MEDIA.test(tagOf(node) ?? "") && !OTHER_ROLE.test(staticText(valueOf(node, "role") ?? node) ?? "") && drawn(node.children).length > 0;
}

function announcesItself(element: ESTree.JSXElement): boolean {
  const role = attribute(element, "role");
  const roleText = role === null || role.value === null ? "" : staticText(role.value);
  return tagOf(element) === "dialog" || attribute(element, "aria-modal") !== null || attribute(element, "popover") !== null || roleText === null || PANEL_ROLE.test(roleText);
}

/** Whether an element around this one is the dialog, or may hand it the role. */
function isInsideDialog(node: Node, source: SourceCode): boolean {
  for (let parent = parentOf(node); parent !== null; parent = parentOf(parent)) {
    if ((parent.type === "JSXAttribute" && parent.name.type === "JSXIdentifier" && SLOT_PROP.test(parent.name.name)) || (parent.type === "JSXElement" && (announcesItself(parent) || attribute(parent, "asChild") !== null || DIALOG.test(source.getText(parent.openingElement.name))))) return true;
  }
  return false;
}

function comparesTarget(handler: Node): boolean {
  return some(handler, (node) => {
    if (node.type !== "BinaryExpression" || !EQUALITY.test(node.operator)) return false;
    const sides = [calledName(node.left), calledName(node.right)];
    return sides.includes("target") && sides.includes("currentTarget");
  });
}

class CoverReader {
  readonly #source: SourceCode;
  readonly #functions: ServerReadTrace;

  constructor(source: SourceCode) {
    this.#source = source;
    this.#functions = new ServerReadTrace(source, null, null, null);
  }

  /** Whether this element covers the page, or the frame around it, and has a panel on it that it closes. */
  isModal(cover: ESTree.JSXElement): boolean {
    if (!isPlain(cover) || !this.#isCover(cover)) return false;
    const layers = drawn(cover.children);
    // In a card or on a map, a clear layer only takes back a selection.
    const isClear = ![cover, ...layers].some((layer) => layer.type === "JSXElement" && this.#isCover(layer) && this.#isTinted(layer));
    if (isClear && !this.#classesOf(cover).includes("fixed")) return false;
    const handlers = pressHandlers(cover);
    if (handlers.length === 0) {
      const pair = this.scrimAndPanel(cover.children);
      if (pair === null || this.#isResponsive(pair)) return false;
      const panelConditions = new Set(this.#conditionsOf(pair.panel));
      return this.#conditionsOf(pair.scrim).every((condition) => panelConditions.has(condition));
    }
    const isSelfOnly = handlers.some((handler) => comparesTarget(this.#functions.functionOf(handler) ?? handler));
    return layers.some((child) =>
      child.type === "JSXElement" && isPanel(child) && !this.#isCover(child) && (isSelfOnly || pressHandlers(child).some((handler) => this.#onlyStops(handler))) && this.#closes(cover, child));
  }

  /** An empty cover that closes on a click, and the panel that is drawn over it. */
  scrimAndPanel(children: readonly Node[]): ScrimAndPanel | null {
    const layers = drawn(children);
    const index = layers.findIndex((layer) => layer.type === "JSXElement" && (isPlain(layer) || isButton(layer) && !hasSpread(layer)) && this.#isCover(layer) && drawn(layer.children).length === 0);
    const scrim = layers[index];
    const panel = layers.slice(index + 1).find((layer) => layer.type !== "JSXElement" || tagOf(layer) === null || drawn(layer.children).length > 0);
    return scrim?.type === "JSXElement" && panel?.type === "JSXElement" && isPanel(panel) && this.#closes(scrim, panel) ? { scrim, panel } : null;
  }

  /** Whether these two parts of a fragment are a dialog: the scrim darkens the page, and both come and go together on every screen. A clear scrim lies behind a menu. */
  isDialog(pair: ScrimAndPanel): boolean {
    return this.#conditionsOf(pair.scrim).join(" ") === this.#conditionsOf(pair.panel).join(" ") && this.#isTinted(pair.scrim) && !this.#isResponsive(pair);
  }

  #isTinted(element: ESTree.JSXElement): boolean {
    const style = attribute(element, "style");
    return this.#classesOf(element).some((token) => TINT_CLASS.test(token)) || style !== null && TINT_STYLE.test(this.#source.getText(style));
  }

  #isResponsive({ scrim, panel }: ScrimAndPanel): boolean {
    return [scrim, panel].some((part) => this.#classesOf(part).some((token) => RESPONSIVE.test(token)));
  }

  /** The source of all conditions that an element is drawn under. */
  #conditionsOf(element: Node): readonly string[] {
    const tests: string[] = [];
    for (let child = element, parent = parentOf(element); parent !== null; child = parent, parent = parentOf(parent)) {
      if (parent.type === "LogicalExpression") tests.push(this.#source.getText(parent.left));
      else if (parent.type === "ConditionalExpression") tests.push(`${parent.consequent === child ? "" : "!"}${this.#source.getText(parent.test)}`);
    }
    return tests;
  }

  /** Whether the code, or a component or constant of this file that it uses, has the role. */
  isAnnounced(code: Node, seen = new Set<Node>()): boolean {
    return someValue(code, (node) => {
      if (node.type === "JSXElement" && announcesItself(node)) return true;
      const name = node.type === "JSXElement" ? node.openingElement.name : node;
      const value = name.type === "Identifier" || name.type === "JSXIdentifier" ? localValue(this.#source, name) : null;
      if (value === null) return node.type === "JSXElement" && DIALOG.test(this.#source.getText(name));
      if (seen.has(value)) return false;
      seen.add(value);
      return this.isAnnounced(value, seen);
    });
  }

  #isCover(element: ESTree.JSXElement): boolean {
    const classes = this.#classesOf(element);
    return classes.includes("inset-0") && (classes.includes("fixed") || classes.includes("absolute")) && !classes.includes("opacity-0");
  }

  #classesOf(element: ESTree.JSXElement): readonly string[] {
    const value = valueOf(element, "className");
    return value === null ? [] : this.#classesIn(value);
  }

  /** The classes that an element always has. */
  #classesIn(input: Node): readonly string[] {
    const node = unwrapExpression(input);
    if (node.type === "Identifier") {
      const init = stableConstInitializer(this.#source, node);
      return init === null ? [] : this.#classesIn(init.value);
    }
    if (node.type === "CallExpression") return isClassCompositorCall(node) ? node.arguments.flatMap((argument) => this.#classesIn(argument)) : [];
    // The mark keeps `inset-0${suffix}` from reading as `inset-0`.
    return classTokens(node.type === "TemplateLiteral" ? node.quasis.map((quasi) => quasi.value.cooked ?? "").join("$") : staticText(node) ?? "");
  }

  #onlyStops(handler: Node): boolean {
    const body = this.#functions.functionOf(handler)?.body;
    const only = body?.type === "BlockStatement" && body.body.length === 1 ? body.body[0] : body;
    const call = only?.type === "ExpressionStatement" ? only.expression : only;
    return call?.type === "CallExpression" && calledName(call.callee) === "stopPropagation";
  }

  /** Whether a click on the cover closes the panel, by its name or because something in the panel does the same. */
  #closes(cover: ESTree.JSXElement, panel: ESTree.JSXElement): boolean {
    return pressHandlers(cover).some((handler) => {
      const text = this.#source.getText(handler);
      return this.#isClosing(handler, new Set()) || some(panel, (node) =>
        node.type === "JSXElement" && pressHandlers(node).some((other) => this.#source.getText(other) === text));
    });
  }

  #isClosing(input: Node, seen: Set<Node>): boolean {
    const node = unwrapChain(input);
    if (node.type === "ConditionalExpression") return this.#isClosing(node.consequent, seen) || this.#isClosing(node.alternate, seen);
    if (node.type === "LogicalExpression") return this.#isClosing(node.right, seen);
    if (CLOSING_WORD.test(words(calledName(node) ?? ""))) return true;
    const body = this.#functions.functionOf(node)?.body;
    if (body == null || seen.has(body)) return false;
    seen.add(body);
    return some(body, (call) => call.type === "CallExpression" && (this.#isClosing(call.callee, seen) || isReset(call)));
  }
}

/** A setter that gets false, nothing or the opposite, as in `setOpen(false)` and `onOpenChange(!open)`. */
function isReset({ callee, arguments: [argument] }: ESTree.CallExpression): boolean {
  if (argument === undefined || !SETTER.test(calledName(callee) ?? "")) return false;
  const value = unwrapExpression(functionNode(argument)?.body ?? argument);
  return value.type === "UnaryExpression" && value.operator === "!" || value.type === "Identifier" && value.name === "undefined" ||
    value.type === "Literal" && (value.value === false || value.value === null || value.value === "");
}

export default defineRule({
  meta: {
    type: "problem",
    docs: { description: "Require a panel on a full-screen backdrop to say that it is a dialog.", url: docsUrl(NAME) },
    schema: [],
    messages: {
      missingRole:
        "This panel covers the page, but nothing says it is a dialog, and Tab may still reach the page behind it. Use the project's Dialog, AlertDialog or Sheet; inside a frame, give its portal that container. Without one, put `role=\"dialog\"`, `aria-modal` and a name on the panel, move focus into it, and make Escape close it.",
    },
  },
  createOnce(context) {
    let reader: CoverReader | null = null;
    /** A fragment inside a container draws the same scrim as the container. */
    let handled = new Set<Node>();

    function check(cover: ESTree.JSXElement, code: Node): void {
      if (reader?.isAnnounced(code) === false && !isInsideDialog(code, context.sourceCode)) context.report({ node: cover.openingElement, messageId: "missingRole" });
    }

    return {
      before() {
        if (!context.sourceCode.text.includes("inset-0") || !isProductCode(context)) return false;
        reader = new CoverReader(context.sourceCode);
        handled = new Set();
        return true;
      },
      JSXElement(node) {
        if (reader?.isModal(node) !== true) return;
        const pair = reader.scrimAndPanel(node.children);
        if (pair !== null) handled.add(pair.scrim);
        check(node, node);
      },
      JSXFragment(node) {
        const pair = reader?.scrimAndPanel(node.children) ?? null;
        if (pair === null || handled.has(pair.scrim) || reader?.isDialog(pair) !== true) return;
        handled.add(pair.scrim);
        check(pair.scrim, node);
      },
    };
  },
});
