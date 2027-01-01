/**
 * @fileoverview prefer-form-submit — one action, wired to Enter on a text field and again to a button.
 *
 * A form already sends Enter to its submit button. A second path by hand skips what the button checks.
 */

import { defineRule, type ESTree, type Node, type SourceCode } from "../types.js";
import { forEachOwnAstChild, isFunction, parentOf, rootIdentifier, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { intrinsicTag } from "../utils/jsx-accessibility.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { textWithoutSpaces } from "../utils/same-tokens.js";
import { findVariable, getPropertyName, staticString } from "../utils/static-string.js";
import { attributeString, effectiveAttribute, TEXT_INPUTS } from "./_web-jsx.js";

const NAME = "prefer-form-submit";
/** preventDefault keeps an outer form from submitting; the other keys make another shortcut than plain Enter. */
const OTHER_INTENT: ReadonlySet<string> = new Set(["preventDefault", "ctrlKey", "metaKey", "altKey"]);
const BUTTON_TYPE = /^(?:button|submit)$/u;
const STATE_SETTER = /^set[A-Z]/u;

export default defineRule({
  meta: {
    type: "problem",
    docs: { description: "Submit a text field through its form instead of a separate Enter handler.", url: docsUrl(NAME) },
    schema: [],
    messages: {
      preferFormSubmit:
        "Enter runs '{{action}}' here, past the button that runs it on click. Put the field and the button in a <form> with one onSubmit and make the button type=\"submit\": Enter then stops while the button is disabled and while text is being composed. Inside another form, call event.preventDefault() instead.",
    },
  },
  createOnce(context) {
    return {
      before(): boolean | void {
        const file = { filename: context.filename, cwd: context.cwd };
        if (isTestFile(file) || isGeneratedFile(file, context.sourceCode.text)) return false;
      },
      JSXOpeningElement(node: ESTree.JSXOpeningElement): void {
        const source = context.sourceCode;
        if (!["input", "Input"].includes(elementName(node))) return;
        const type = attributeString(node, source, ["type"]);
        if (type === null || !TEXT_INPUTS.has(type.toLowerCase())) return;
        const attribute = effectiveAttribute(node, ["onKeyDown", "onKeyUp", "onKeyPress"]);
        const handler = handlerOf(attribute);
        if (attribute === undefined || handler === null || !isFunction(handler) || handler.body === null) return;
        const [event] = handler.params;
        if (event?.type !== "Identifier" || some(handler.body, hasOtherIntent)) return;
        const actions = enterActions(handler.body, event.name, source);
        const action = actions.size === 0 ? undefined : sharedWithButton(node, actions, source);
        if (action !== undefined) context.report({ node: attribute, messageId: "preferFormSubmit", data: { action } });
      },
    };
  },
});

function elementName(node: ESTree.JSXOpeningElement): string {
  return intrinsicTag(node) ?? (node.name.type === "JSXIdentifier" ? node.name.name : "");
}

function handlerOf(attribute: ESTree.JSXAttribute | ESTree.JSXSpreadAttribute | undefined): Node | null {
  if (attribute?.type !== "JSXAttribute" || attribute.value?.type !== "JSXExpressionContainer") return null;
  return unwrapExpression(attribute.value.expression);
}

/** Whether the node or a descendant outside nested functions matches. */
function some(node: Node, predicate: (node: Node) => boolean): boolean {
  return predicate(node) || forEachOwnAstChild(node, (child) => !isFunction(child) && some(child, predicate));
}

function hasOtherIntent(node: Node): boolean {
  return node.type === "MemberExpression" && OTHER_INTENT.has(getPropertyName(node) ?? "");
}

/** The calls that run only after `event.key === "Enter"` held. */
function enterActions(body: Node, event: string, source: SourceCode): ReadonlySet<string> {
  const actions = new Set<string>();
  some(body, (node) => {
    if (node.type === "IfStatement" && requiresEnter(node.test, event)) {
      collectCalls(node.consequent, event, source, actions);
    } else if (node.type === "LogicalExpression" && node.operator === "&&" && requiresEnter(node.left, event)) {
      collectCalls(node.right, event, source, actions);
    }
    return false;
  });
  return actions;
}

function requiresEnter(node: Node, event: string): boolean {
  const test = unwrapExpression(node);
  if (test.type === "LogicalExpression") return test.operator === "&&" && (requiresEnter(test.left, event) || requiresEnter(test.right, event));
  if (test.type !== "BinaryExpression" || !["===", "=="].includes(test.operator)) return false;
  const isKey = (side: Node): boolean => {
    const member = unwrapExpression(side);
    return member.type === "MemberExpression" && getPropertyName(member) === "key" && member.object.type === "Identifier" && member.object.name === event;
  };
  return (isKey(test.left) && staticString(test.right) === "Enter") || (isKey(test.right) && staticString(test.left) === "Enter");
}

/** Adds each call of the component's own functions, written without spaces, so that equal calls compare equal. */
function collectCalls(root: Node, event: string | undefined, source: SourceCode, calls: Set<string>): void {
  some(root, (node) => {
    if (node.type === "CallExpression" && isOwnAction(node.callee, source) && !node.arguments.some((argument) => mentions(argument, event))) {
      calls.add(textWithoutSpaces(node, source));
    }
    return false;
  });
}

function mentions(node: Node, name: string | undefined): boolean {
  return name !== undefined && some(node, (part) => part.type === "Identifier" && part.name === name);
}

/** Imported helpers wrap or log an action, and a state setter closes or clears something. */
function isOwnAction(callee: Node, source: SourceCode): boolean {
  const target = unwrapExpression(callee);
  const root = target.type === "Identifier" || target.type === "MemberExpression" ? rootIdentifier(target) : null;
  if (root === null || STATE_SETTER.test(target.type === "Identifier" ? target.name : (getPropertyName(target) ?? ""))) return false;
  const variable = findVariable(source.getScope(root), root.name);
  return variable !== null && variable.defs.length > 0 && variable.defs.every((definition) => definition.type !== "ImportBinding");
}

/** The action that a button in the nearest shared element also runs, when a form could hold both. */
function sharedWithButton(input: ESTree.JSXOpeningElement, actions: ReadonlySet<string>, source: SourceCode): string | undefined {
  const ancestors: Node[] = [];
  const element = parentOf(input) ?? input;
  for (let ancestor = parentOf(element); ancestor !== null; ancestor = parentOf(ancestor)) ancestors.push(ancestor);
  // Forms cannot nest.
  if (ancestors.some(isForm)) return undefined;
  const end = ancestors.findIndex(isFunction);
  for (const ancestor of ancestors.slice(0, end === -1 ? undefined : end)) {
    if (ancestor.type !== "JSXElement" && ancestor.type !== "JSXFragment") continue;
    let action: string | undefined;
    some(ancestor, (node) => {
      if (node.type === "JSXOpeningElement") action = [...clickActions(node, source)].find((call) => actions.has(call));
      return action !== undefined;
    });
    if (action !== undefined) return some(ancestor, isForm) ? undefined : action;
  }
  return undefined;
}

function isForm(node: Node): boolean {
  return node.type === "JSXElement" && /^form$|Form$/u.test(elementName(node.openingElement));
}

function clickActions(node: ESTree.JSXOpeningElement, source: SourceCode): ReadonlySet<string> {
  const calls = new Set<string>();
  if (!isButton(node, source)) return calls;
  const handler = handlerOf(effectiveAttribute(node, ["onClick"]));
  if (handler === null) return calls;
  if (isFunction(handler)) {
    const [event] = handler.params;
    if (handler.body !== null) collectCalls(handler.body, event?.type === "Identifier" ? event.name : undefined, source, calls);
  } else if (isOwnAction(handler, source)) {
    calls.add(`${textWithoutSpaces(handler, source)}()`);
  }
  return calls;
}

function isButton(node: ESTree.JSXOpeningElement, source: SourceCode): boolean {
  // A component of any name is a button when it is given the `type` of one.
  const name = elementName(node);
  return /^button$|Button$/u.test(name) || (/^[A-Z]/u.test(name) && BUTTON_TYPE.test(attributeString(node, source, ["type"]) ?? ""));
}
