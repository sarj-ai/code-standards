/**
 * @fileoverview no-dead-button — a button that nothing listens to takes the focus, is announced, and does nothing.
 */

import { defineRule, type ESTree, type Node, type SourceCode, type TsVariable } from "../types.js";
import { forEachAstChild, isFunction, parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { intrinsicTag, isHidden, tagOf } from "../utils/jsx-accessibility.js";
import { localValue } from "../utils/stable-value-binding.js";
import { findVariable } from "../utils/static-string.js";
import { isProductCode, some } from "./_server-reads.js";
import { attributeString } from "./_web-jsx.js";

const NAME = "no-dead-button";
// Any other attribute, such as `ref`, `id`, `disabled`, `form` or `hx-get`, can give the button a purpose.
const LOOK = /^(?:key|class(?:Name)?|style|type|title|lang|dir|role|tabIndex|command|popoverTargetAction|aria-(?!disabled|hidden)[a-z]+|data-(?:test-?id|cy|slot|state|active)|animate|custom|exit|initial|layout(?:Id)?|transition|variants|viewport|while[A-Z]\w*)$/u;
const GUARD_ATTR = /^(?:aria-disabled|aria-hidden|disabled|hidden|inert)$/u;
const ACTING_ATTRIBUTE = /^(?:on(?:Action|Click(?:Capture)?|DoubleClick|Key(?:Down|Press|Up)(?:Capture)?|Mouse(?:Down|Up)(?:Capture)?|Pointer(?:Down|Up)(?:Capture)?|Press|Tap|Toggle|Touch(?:End|Start)(?:Capture)?)(?:=|$)|(?:aria-hidden|asChild|disabled|hidden|inert)(?!=(?:"false"|\{false\})|-))/u;
const ACTING_COMPONENT = /(?:Anchor|Clickable|Close|(?:Disclosure|Menu|Popover|Radio|Tab)Button|Link|Pressable|Slot|Toggle|Tooltip|Touchable|Trigger)$/u;
// Any other component around a single button can clone it.
const PLAIN_COMPONENT = /(?:Animat\w*|Bar|Boundary|Box|Card|Center|Container|Content|Flex|Footer|Frame|Fragment|Grid|Group|Header|Layout|List|Panel|Presence|Provider|Row|Section|Shell|Stack|Suspense|Wrap(?:per)?)$/u;
const OWN_PROPS = /^\{\.\.\.(?:others?|props|rest)\}$/u;
const FORM_PART = /\b(?:useForm\w*|useActionState|useFormStatus)[(<]|<(?:input|select|textarea|\w*(?:Field|Input|Select|Textarea))\b[^>]*\bname=/u;
const FORM_COMPONENT_NAME = /(?:Form|Field|Submit)/u;
// Something beside or inside the button that appears when the button has the pointer or the focus.
const GROUP_REVEALED = /\bgroup-(?:hover|focus[a-z-]*)(?:\/\w+)?:(?:block|flex|grid|inline|opacity-100|visible)/u;
const PEER_REVEALED = /\bpeer-(?:hover|focus[a-z-]*)(?:\/\w+)?:(?:block|flex|grid|inline|opacity-100|visible)/u;
const LISTENS = /\baddEventListener\(\s*["'`](?:click|key|mouse|pointer|touch)|\.on(?:click|keydown|pointer\w+)\b/u;
const SEARCHES_BUTTON = /\b(?:closest|getElementsByTagName|matches|querySelector(?:All)?)(?:<[^>]*>)?\(\s*["'`][^"'`]*\bbutton\b/u;
const SELECTOR_CALL = /^(?:closest|matches|querySelector(?:All)?)$/u;
const HANDLE_ATTR = /^(?:cancel|draggableHandle|handle)$/u;
// Mail, PDF and server markup run no handler.
const STATIC_MARKUP = /["'](?:@react-(?:email|pdf)\/|@vercel\/og|hono\/jsx|next\/og|react-dom\/server)/u;

function isStaticFalsyGuard(entry: ESTree.JSXAttribute, source: SourceCode): boolean {
  return GUARD_ATTR.test(source.getText(entry.name)) && isStaticFalsyValue(entry.value);
}

function isStaticFalsyValue(value: ESTree.JSXAttribute["value"]): boolean {
  if (value === null) return false;
  if (value.type === "Literal") return value.value === "false";
  if (value.type !== "JSXExpressionContainer") return false;
  const expr = unwrapExpression(value.expression);
  return expr.type === "Literal" && (expr.value === false || expr.value === "false");
}

function isEmptyHandler(entry: ESTree.JSXAttribute, source: SourceCode): boolean {
  if (!/^on[A-Z]/u.test(source.getText(entry.name)) || entry.value?.type !== "JSXExpressionContainer") return false;
  const expr = unwrapExpression(entry.value.expression);
  if (isEmptyExpr(expr)) return true;
  if (!isFunction(expr) || expr.body === null) return false;
  if (expr.body.type !== "BlockStatement") return isEmptyExpr(expr.body);
  const statements = expr.body.body.filter((stmt) => stmt.type !== "EmptyStatement");
  if (statements.length === 0) return true;
  const [only, ...rest] = statements;
  return rest.length === 0 && only?.type === "ReturnStatement" && (only.argument === null || isEmptyExpr(only.argument));
}

function isEmptyExpr(node: Node): boolean {
  const expr = unwrapExpression(node);
  if (expr.type === "Literal") return expr.value === null;
  if (expr.type === "Identifier") return expr.name === "undefined";
  if (expr.type === "UnaryExpression" && expr.operator === "void") {
    const arg = unwrapExpression(expr.argument);
    return arg.type === "Literal" || arg.type === "Identifier";
  }
  return false;
}

function collectSelectorTokens(root: Node, source: SourceCode, into: Set<string>): void {
  const visit = (node: Node): void => {
    if (node.type === "Literal" && typeof node.value === "string") {
      for (const [, name] of node.value.matchAll(/[#.]([\w-]+)/gu)) {
        if (name !== undefined) into.add(name);
      }
      return;
    }
    if (node.type === "TemplateElement") {
      for (const [, name] of node.value.raw.matchAll(/[#.]([\w-]+)/gu)) {
        if (name !== undefined) into.add(name);
      }
      return;
    }
    forEachAstChild(node, source.visitorKeys, visit);
  };
  visit(root);
}

function collectSelectedNames(program: ESTree.Program, source: SourceCode, listens: boolean): ReadonlySet<string> {
  const selected = new Set<string>();
  const visit = (node: Node): void => {
    if (listens && node.type === "CallExpression") {
      const callee = unwrapExpression(node.callee);
      const method = callee.type === "MemberExpression" && !callee.computed && callee.property.type === "Identifier"
        ? callee.property.name
        : "";
      const [arg] = node.arguments;
      if (SELECTOR_CALL.test(method) && arg !== undefined) collectSelectorTokens(arg, source, selected);
    } else if (node.type === "JSXAttribute" && node.name.type === "JSXIdentifier" && HANDLE_ATTR.test(node.name.name) && node.value !== null) {
      collectSelectorTokens(node.value, source, selected);
    }
    forEachAstChild(node, source.visitorKeys, visit);
  };
  visit(program);
  return selected;
}

function attributeClassTokens(entry: ESTree.JSXAttribute, source: SourceCode): readonly string[] {
  if (entry.value === null) return [];
  const tokens: string[] = [];
  const visit = (node: Node): void => {
    if (node.type === "Literal" && typeof node.value === "string") {
      tokens.push(...node.value.split(/\s+/u).filter(Boolean));
      return;
    }
    if (node.type === "TemplateElement") {
      tokens.push(...node.value.raw.split(/\s+/u).filter(Boolean));
      return;
    }
    forEachAstChild(node, source.visitorKeys, visit);
  };
  visit(entry.value);
  return tokens;
}

// Looks for something around a button that can make it work.
class Surroundings {
  readonly #source: SourceCode;
  readonly #listens: boolean;
  // Without a type, the button submits a form around it.
  readonly #isSubmit: boolean;
  // The only use of the component to follow, or null for all.
  #use: Node | null;
  readonly #seen = new Set<Node>();

  constructor(source: SourceCode, isSubmit: boolean, use: Node | null) {
    this.#source = source;
    this.#listens = LISTENS.test(source.text);
    this.#isSubmit = isSubmit;
    this.#use = use;
  }

  // `isAlone` is true as long as no element stands between the button and the node.
  act(start: Node, isAlone: boolean): boolean {
    if (this.#seen.has(start)) return false;
    this.#seen.add(start);
    let alone = isAlone;
    let hasOwnSpread = false;
    for (let node = start, parent = parentOf(start); parent !== null; node = parent, parent = parentOf(node)) {
      if (parent.type === "JSXElement" && this.#hasOwnPropsSpread(parent)) hasOwnSpread = true;
      const outcome = this.#stepParent(node, parent, { isAlone: alone, hasOwnSpread });
      if (outcome !== null) return outcome;
      if (parent.type === "JSXElement") alone = false;
    }
    return false;
  }

  #hasOwnPropsSpread(element: ESTree.JSXElement): boolean {
    return element.openingElement.attributes.some(
      (entry) => entry.type === "JSXSpreadAttribute" && OWN_PROPS.test(this.#source.getText(entry)),
    );
  }

  #stepParent(node: Node, parent: Node, state: { readonly isAlone: boolean; readonly hasOwnSpread: boolean }): boolean | null {
    switch (parent.type) {
      case "JSXElement":
        return this.#elementActs(parent, state.isAlone) ? true : null;
      case "JSXAttribute":
        return state.isAlone || /^(?:render|\w*trigger$)/iu.test(this.#source.getText(parent.name)) ? true : null;
      case "CallExpression":
        return state.isAlone && parent.callee !== node && !isFunction(node) ? true : null;
      case "Property":
      case "AssignmentExpression":
        return state.isAlone ? true : null;
      case "ExportDefaultDeclaration":
        return state.isAlone || state.hasOwnSpread ? true : null;
      case "FunctionDeclaration":
      case "VariableDeclarator": {
        const text = this.#source.getText(parent);
        const componentName = parent.id?.type === "Identifier" ? parent.id.name : "";
        return this.#isSubmit && (FORM_PART.test(text) || FORM_COMPONENT_NAME.test(componentName)) && !/<form\b/u.test(text) ||
          this.#usesAct(parent.id, state);
      }
      default:
        return null;
    }
  }

  #elementActs(element: ESTree.JSXElement, isAlone: boolean): boolean {
    const { attributes, name } = element.openingElement;
    const tag = tagOf(element);
    // A non-call spread on a `motion` element sets its animation; prop-getter calls (`getRootProps()`) and other spreads may attach handlers.
    if (attributes.some((entry) => {
      const text = this.#source.getText(entry);
      if (entry.type === "JSXSpreadAttribute") {
        if (OWN_PROPS.test(text)) return false;
        return tag === null || name.type === "JSXIdentifier" || unwrapExpression(entry.argument).type === "CallExpression";
      }
      return ACTING_ATTRIBUTE.test(text) || this.#listens && entry.name.name === "ref";
    })) return true;
    if (tag !== null) return /^(?:a|label|select)$/u.test(tag) || this.#isSubmit && tag === "form";
    const text = this.#source.getText(name);
    const component = name.type === "JSXIdentifier" ? localValue(this.#source, name) : null;
    if (component !== null && some(component, isFunction)) return this.#componentActs(component);
    const resolvedName = component?.type === "MemberExpression" ? this.#source.getText(component) : text;
    if (this.#isSubmit && /form/iu.test(text)) return true;
    if (PLAIN_COMPONENT.test(resolvedName)) return false;
    return ACTING_COMPONENT.test(resolvedName) ||
      component === null && isAlone && element.children.filter((child) => child.type !== "JSXText" || child.value.trim() !== "").length === 1;
  }

  #componentActs(component: Node): boolean {
    if (this.#seen.has(component)) return false;
    this.#seen.add(component);
    return some(component, (part) => part.type === "JSXElement" && some(part, (child) => child.type === "Identifier" && child.name === "children") && this.#elementActs(part, false) ||
      part.type === "CallExpression" && /cloneElement$/u.test(this.#source.getText(part.callee)) &&
        (part.arguments[1]?.type !== "ObjectExpression" || /\bon[A-Z]|\.\.\./u.test(this.#source.getText(part))));
  }

  // A component that is only the button (or spreads its own props onto a wrapper) can be wired by whoever imports it.
  #usesAct(id: Node | null, state: { readonly isAlone: boolean; readonly hasOwnSpread: boolean }): boolean {
    const use = this.#use;
    this.#use = null;
    if (use !== null) return this.act(use, state.isAlone);
    const variable = id?.type === "Identifier" ? findVariable(this.#source.getScope(id), id.name) : null;
    if (variable === null) return state.isAlone || state.hasOwnSpread;
    return (state.isAlone || state.hasOwnSpread) && isExported(variable) || variable.references.some((reference) => {
      const parent = parentOf(reference.identifier);
      if (reference.isWrite() || parent === null || parent.type === "JSXClosingElement") return false;
      if (parent.type === "JSXOpeningElement" && state.hasOwnSpread && this.#openingHasActingProp(parent)) return true;
      return this.act(parent.type === "JSXOpeningElement" ? parent.parent : parent.type === "CallExpression" && parent.callee === reference.identifier ? parent : reference.identifier, state.isAlone);
    });
  }

  #openingHasActingProp(opening: ESTree.JSXOpeningElement): boolean {
    return opening.attributes.some((entry) =>
      entry.type === "JSXSpreadAttribute"
        ? !OWN_PROPS.test(this.#source.getText(entry))
        : ACTING_ATTRIBUTE.test(this.#source.getText(entry)),
    );
  }
}

function isExported(variable: TsVariable): boolean {
  const definition = variable.defs[0]?.node;
  const declaration = definition?.type === "VariableDeclarator" ? parentOf(definition) : definition;
  return declaration != null && /^Export/u.test(parentOf(declaration)?.type ?? "") || variable.references.some(({ identifier }) => /^Export/u.test(parentOf(identifier)?.type ?? ""));
}

// The places that draw this component without the handler that it hands to its button.
function usesWithout(source: SourceCode, entry: ESTree.JSXAttribute, button: ESTree.JSXElement): readonly ESTree.JSXElement[] {
  const value = entry.value?.type === "JSXExpressionContainer" ? entry.value.expression : null;
  const handler = value?.type === "Identifier" ? findVariable(source.getScope(value), value.name) : null;
  const definition = handler?.defs[0];
  const property = definition === undefined ? null : parentOf(definition.name);
  if (handler?.references.length !== 1 || definition?.type !== "Parameter" || property?.type !== "Property" || property.value !== definition.name) return [];
  const component = definition.node;
  if (!isFunction(component) || parentOf(property) !== component.params[0] || isConditionallyRendered(button, component)) return [];
  const declarator = parentOf(component);
  const id = component.type === "FunctionDeclaration" ? component.id : declarator?.type === "VariableDeclarator" ? declarator.id : null;
  const prop = source.getText(property.key);
  const componentVar = id?.type === "Identifier" ? findVariable(source.getScope(id), id.name) : null;
  return componentVar?.references.flatMap(({ identifier }) => {
    const opening = parentOf(identifier);
    if (opening?.type !== "JSXOpeningElement") return [];
    const element = opening.parent;
    const omitsHandler = opening.attributes.every(
      (given) => given.type === "JSXAttribute" && (given.name.name !== prop || isEmptyHandler(given, source)),
    );
    return element.type === "JSXElement" && omitsHandler ? [element] : [];
  }) ?? [];
}

function isConditionallyRendered(button: ESTree.JSXElement, component: Node): boolean {
  const body = isFunction(component) ? component.body : null;
  let enclosingStmt: Node | null = null;
  for (let cur: Node | null = parentOf(button); cur !== null && cur !== component && cur !== body; cur = parentOf(cur)) {
    if (cur.type === "ConditionalExpression" || cur.type === "LogicalExpression" || cur.type === "IfStatement") return true;
    enclosingStmt = cur;
  }
  if (body?.type !== "BlockStatement") return false;
  for (const stmt of body.body) {
    if (stmt === enclosingStmt) break;
    if (some(stmt, (part) => part.type === "ReturnStatement")) return true;
  }
  return false;
}

function revealsTooltip(source: SourceCode, button: ESTree.JSXElement): boolean {
  const buttonText = source.getText(button.openingElement);
  if (/\bgroup\b/u.test(buttonText) && button.children.some((child) => GROUP_REVEALED.test(source.getText(child)))) return true;
  const parent = parentOf(button);
  if (parent?.type !== "JSXElement") return false;
  const siblings = parent.children.filter((child) => child !== button && (child.type !== "JSXText" || child.value.trim() !== ""));
  if (/\bpeer\b/u.test(buttonText) && siblings.some((child) => PEER_REVEALED.test(source.getText(child)))) return true;
  return /\bgroup\b/u.test(source.getText(parent.openingElement)) &&
    siblings.some((child) => {
      const text = source.getText(child);
      return GROUP_REVEALED.test(text) && (siblings.length === 1 || /\brole=["']tooltip["']|\bgroup-focus/u.test(text));
    });
}

export default defineRule({
  meta: {
    type: "problem",
    docs: { description: "Disallow a button that does nothing when it is pressed.", url: docsUrl(NAME) },
    schema: [],
    messages: {
      deadButton:
        "Nothing happens when this button is pressed, yet it looks live, takes the focus and is announced as a button. Give it its action (or set `type=\"submit\"` if it submits a form). If it has none yet, leave it out, or set `disabled` and say why. If it only belongs to a picture of an interface, use a `<span>` without `role=\"button\"`, or put `inert` on the whole picture.",
    },
  },
  createOnce(context) {
    let selected: ReadonlySet<string> = new Set();

    return {
      before() {
        const { text } = context.sourceCode;
        if (!/<(?:(?:m|motion)\.)?button\b|\brole\s*=/u.test(text) || STATIC_MARKUP.test(text) || LISTENS.test(text) && SEARCHES_BUTTON.test(text) || !isProductCode(context)) return false;
        selected = collectSelectedNames(context.sourceCode.ast, context.sourceCode, LISTENS.test(text));
        return true;
      },
      JSXElement(node) {
        const source = context.sourceCode;
        const opening = node.openingElement;
        const tag = intrinsicTag(opening);
        const isNativeButton = tag === "button";
        const isRoleButton = !isNativeButton && tag !== null && attributeString(opening, source, ["role"]) === "button";
        if (!isNativeButton && !isRoleButton || isHidden(opening, source)) return;
        const purposes = opening.attributes.filter((entry) =>
          entry.type === "JSXSpreadAttribute" ||
          !LOOK.test(source.getText(entry.name)) && !isEmptyHandler(entry, source) && !isStaticFalsyGuard(entry, source),
        );
        const [purpose] = purposes;
        const type = isNativeButton ? attributeString(opening, source, ["type"]) : "button";
        const isSelectedByClass = selected.size > 0 && opening.attributes.some(
          (entry) => entry.type === "JSXAttribute" && entry.name.type === "JSXIdentifier" && /^class/u.test(entry.name.name) &&
            attributeClassTokens(entry, source).some((name) => selected.has(name)),
        );
        if (purposes.length > 1 || type !== "" && type !== "button" || revealsTooltip(source, node) || isSelectedByClass) return;
        const dead = purpose === undefined
          ? [null]
          : purpose.type === "JSXAttribute" && /^on[A-Z]/u.test(source.getText(purpose.name))
            ? usesWithout(source, purpose, node)
            : [];
        for (const use of dead) {
          if (!new Surroundings(source, isNativeButton && type === "", use).act(node, true)) context.report({ node: (use ?? node).openingElement, messageId: "deadButton" });
        }
      },
    };
  },
});
