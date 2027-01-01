/**
 * @fileoverview require-announced-action-error — an error that appears after an action must reach a screen reader.
 */

import { defineRule, type ESTree, type Node, type SourceCode, type TsVariable } from "../types.js";
import { outerExpression, parentOf, rootIdentifier, unwrapChain, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { attributeText, hasHiddenAncestor, isHidden, staticText } from "../utils/jsx-accessibility.js";
import { hookTupleElement } from "../utils/react-transition.js";
import { enclosingFunction, localValue, stableConstInitializer } from "../utils/stable-value-binding.js";
import { stateForSetter } from "../utils/state-for-setter.js";
import { findVariable, getPropertyName } from "../utils/static-string.js";
import { calledName, type FunctionNode, functionNode, isArrayCallback, isProductCode, some, someValue, words } from "./_server-reads.js";

const NAME = "require-announced-action-error";
const ERROR_NAME = /\b(?:err|errors?|failed|failure)\b/u;
const ERROR_TEXT = /\b(?:errors?|fail(?:ed|ure)?|invalid|required|unable|wrong|could ?n[o'’]t|try again)\b/u;
const LIVE_ROLE = /^(?:alert|log|status)$/u;
// A component with such a name may be the live region.
const LIVE_NAME = /alert|announce|banner|callout|error|feedback|live|message|notice|notif|snackbar|status|toast/iu;
const LIVE_NAME_END = /(?:Alert|Banner|Error|Message|Toast)$/u;
const CONTROL = /^(?:a|button|input|label|option|select|textarea)$/u;
// An `id` lets a field describe itself with the text; the others move the focus.
const TIE = /^(?:autoFocus|id|ref)$/u;
const TYPING = /^on(?:Input|(?:Text|Value)?Change)$/u;
const PICKED_TYPE = /^(?:checkbox|file|radio)$/u;
// What a component or the page does by itself is no action of the user, and what fails when something opens is a first load.
const ACTION = /^(?:action|formAction|on(?!\w*(?:[cC]onnect|End|Error|Load|Open|Progress|Ready|Time|Enter|Leave|Move|Over|Scroll|Focus))[A-Z]\w*)$/u;
const RETURNS_CALLBACK = /^(?:useCallback|useEffectEvent|handleSubmit)$/u;
const ANNOUNCING_CALL = /(?:^|\.)(?:toast(?:[A-Z]\w*|(?:er)?(?:\.\w+)?)|(?!set[A-Z])\w*(?:Toast|Snackbar)|alert|message(?:Api)?\.error|notifications?\.\w+|notify\w*|(?:a|setA)nnounce\w*|(?:f|setF)ocus\w*|reportValidity|showModal)$/u;
const BRANCH = /^(?:CatchClause|ConditionalExpression|IfStatement|LogicalExpression)$/u;
const CALLED_NAME = /[\w$]+(?:\?\.)?\(/gu;
const EQUALITY = /^[!=]==?$/u;

type Gate = ESTree.ConditionalExpression | ESTree.LogicalExpression;
type Trigger = "action" | "other" | "typing";

interface ErrorState {
  readonly owner: FunctionNode | null;
  // Every value but an empty one is an error.
  readonly isAlwaysError: boolean;
  // Where the state is read, and where its setter stores something.
  readonly uses: readonly Node[];
}

function variableOf(source: SourceCode, node: Node | null | undefined): TsVariable | null {
  return node?.type === "Identifier" ? findVariable(source.getScope(node), node.name) : null;
}

function readsOf(variable: TsVariable | null): readonly Node[] {
  return variable?.references.flatMap((reference) => reference.isWrite() ? [] : [reference.identifier]) ?? [];
}

function isEmpty(input: Node): boolean {
  const node = unwrapExpression(input);
  return node.type === "Literal" && !node.value || node.type === "Identifier" && node.name === "undefined";
}

function valuesOf(input: Node): readonly Node[] {
  const node = unwrapExpression(input);
  if (node.type === "ConditionalExpression") return [node.consequent, node.alternate].flatMap(valuesOf);
  return isEmpty(node) ? [] : [node];
}

// Finds the states that hold an error and are set by an action of the user.
class ErrorStates {
  readonly #source: SourceCode;
  readonly #known = new Map<TsVariable, ErrorState | null>();

  constructor(source: SourceCode) {
    this.#source = source;
  }

  // The state whose error makes a condition come to `outcome`.
  behind(test: Node, outcome: boolean): ErrorState | null {
    const node = unwrapChain(test);
    if (node.type === "UnaryExpression" && node.operator === "!") return this.behind(node.argument, !outcome);
    if (node.type === "LogicalExpression") {
      const [first, second] = [node.left, node.right].map((side) => this.behind(side, outcome));
      return (node.operator === "&&") === outcome ? first ?? second ?? null : first != null && second != null ? first : null;
    }
    if (node.type === "BinaryExpression" && EQUALITY.test(node.operator)) return this.#compared(node, node.operator.startsWith("=") === outcome);
    return outcome ? this.#behindValue(node) : null;
  }

  #behindValue(node: Node): ErrorState | null {
    if (node.type === "ConditionalExpression") return isEmpty(node.alternate) ? this.behind(node.test, true) : isEmpty(node.consequent) ? this.behind(node.test, false) : null;
    if (node.type === "CallExpression") return node.arguments.map((argument) => this.behind(argument, true)).find((state) => state !== null) ?? null;
    if (node.type === "MemberExpression") {
      return ERROR_NAME.test(words(getPropertyName(node) ?? "")) ? this.#stateAt(node) : this.behind(node.object, true);
    }
    const state = this.#stateAt(node);
    if (state !== null) return state.isAlwaysError ? state : null;
    const init = node.type === "Identifier" ? stableConstInitializer(this.#source, node)?.value : undefined;
    return init === undefined ? null : this.behind(init, true);
  }

  #compared({ left, right }: { readonly left: Node; readonly right: Node }, isSame: boolean): ErrorState | null {
    if (isEmpty(right) === isSame) return null;
    return isSame && ERROR_NAME.test(words(this.#source.getText(right))) ? this.#stateAt(left) : this.behind(left, true);
  }

  #stateAt(node: Node): ErrorState | null {
    const variable = variableOf(this.#source, rootIdentifier(unwrapChain(node)));
    if (variable === null) return null;
    const known = this.#known.get(variable);
    if (known !== undefined) return known;
    const state = this.#stateOf(variable);
    this.#known.set(variable, state);
    return state;
  }

  #stateOf(variable: TsVariable): ErrorState | null {
    const declarator = variable.defs[0]?.node;
    if (declarator?.type !== "VariableDeclarator") return null;
    const owner = enclosingFunction(declarator);
    const isNamed = ERROR_NAME.test(words(variable.name));
    if (hookTupleElement(this.#source, variable, "useActionState", 0)) return { owner, isAlwaysError: isNamed, uses: readsOf(variable) };
    const setter = variableOf(this.#source, declarator.id.type === "ArrayPattern" ? declarator.id.elements[1] : null);
    if (setter === null || stateForSetter(this.#source, setter)?.state !== variable) return null;
    const sets = readsOf(setter).filter((use) => parentOf(use)?.type !== "ArrayExpression" && storedBy(use)?.length !== 0);
    // An error that appears while the user types belongs to the field, and an alert would speak at every key.
    const triggers = new Set(sets.flatMap((use) => this.#triggers(use, owner, new Set()).filter((trigger) => trigger !== "typing" || isNamed || this.#isError(use, true))));
    if (triggers.size !== 1 || !triggers.has("action") || sets.every((use) => this.#isChosen(use, variable, owner))) return null;
    return { owner, isAlwaysError: isNamed || sets.every((use) => this.#isError(use, false)), uses: [...readsOf(variable), ...sets] };
  }

  // An object that only mentions an error may also hold a result, and the name of a called function doesn't say what it returns.
  #isError(use: Node, countsObject: boolean): boolean {
    for (let node = use, parent = parentOf(node); parent !== null; node = parent, parent = parentOf(node)) {
      if (parent.type === "CatchClause" || parent.type === "CallExpression" && parent.callee !== node && calledName(unwrapExpression(parent.callee)) === "catch" ||
        parent.type === "Property" && getPropertyName(parent) === "onError") return true;
    }
    return storedBy(use)?.every((value) => (countsObject || value.type !== "ObjectExpression") && ERROR_TEXT.test(words(this.#source.getText(value).replaceAll(CALLED_NAME, "(")))) === true;
  }

  // A tab, a filter or a picked row is a choice of the user, not an outcome, also when its name speaks of errors.
  #isChosen(use: Node, state: TsVariable, owner: FunctionNode | null): boolean {
    const handler = enclosingFunction(use);
    const values = storedBy(use);
    if (handler === null || values === null || isHelper(this.#source, handler)) return false;
    const isGiven = (node: Node): boolean => {
      const variable = variableOf(this.#source, node);
      const definition = variable?.defs[0];
      return variable === state || definition?.type === "Parameter" && definition.node !== owner && (!isCallback(definition.node as FunctionNode) || isArrayCallback(definition.node as FunctionNode));
    };
    if (values.every(isGiven)) return true;
    for (let node = parentOf(use); node !== null && node !== handler; node = parentOf(node)) if (BRANCH.test(node.type)) return false;
    if (handler.async || isCallback(handler) || values.some((value) => some(value, (part) => part.type === "CallExpression"))) return false;
    return !ERROR_NAME.test(words(state.name)) || values.every((value) => value.type === "Literal" && value.value === true || functionNode(value) !== null || some(value, isGiven));
  }

  #triggers(use: Node, owner: FunctionNode | null, seen: Set<Node>): readonly Trigger[] {
    const node = outerExpression(use);
    const parent = parentOf(node);
    if (parent === null || seen.has(node)) return [];
    seen.add(node);
    const follow = (next: Node | null): readonly Trigger[] => {
      if (next === null || next === owner) return ["other"];
      const name = next.type === "FunctionDeclaration" || next.type === "VariableDeclarator" ? next.id : null;
      return name === null ? this.#triggers(next, owner, seen) : readsOf(variableOf(this.#source, name)).flatMap(follow);
    };
    if (parent.type === "CallExpression") {
      const name = parent.callee === node ? "" : calledName(unwrapExpression(parent.callee)) ?? "";
      if (RETURNS_CALLBACK.test(name)) return follow(parent);
      return /^use[A-Z]/u.test(name) ? ["other"] : follow(enclosingFunction(parent));
    }
    if (parent.type === "JSXExpressionContainer") return [triggerOf(parentOf(parent))];
    if (parent.type === "ArrayExpression") return [];
    return /^(?:VariableDeclarator|ConditionalExpression|LogicalExpression|ObjectExpression|Property)$/u.test(parent.type) ? follow(parent) : ["other"];
  }
}

function storedBy(setter: Node): readonly Node[] | null {
  const call = parentOf(setter);
  return call?.type === "CallExpression" && call.callee === setter ? call.arguments.flatMap(valuesOf) : null;
}

function isCallback(fn: FunctionNode): boolean {
  const user = parentOf(fn);
  return user?.type === "Property" || user?.type === "CallExpression" && !RETURNS_CALLBACK.test(calledName(unwrapExpression(user.callee)) ?? "");
}

// Another function calls this one, as `submit` calls `fail`. An event handler in the JSX doesn't count.
function isHelper(source: SourceCode, fn: FunctionNode): boolean {
  const user = parentOf(fn);
  const declared = fn.type === "FunctionDeclaration" ? fn : user?.type === "CallExpression" ? parentOf(user) : user;
  const name = declared?.type === "FunctionDeclaration" || declared?.type === "VariableDeclarator" ? declared.id : null;
  return readsOf(variableOf(source, name)).some((read) => {
    const call = parentOf(read);
    const caller = call?.type === "CallExpression" && call.callee === read ? enclosingFunction(call) : null;
    return caller !== null && parentOf(caller)?.type !== "JSXExpressionContainer";
  });
}

function triggerOf(attribute: Node | null): Trigger {
  const name = attribute?.type === "JSXAttribute" && attribute.name.type === "JSXIdentifier" ? attribute.name.name : "";
  const element = attribute === null ? null : parentOf(attribute);
  if (element?.type === "JSXOpeningElement" && TYPING.test(name) && tagOf(element) !== "select" && !PICKED_TYPE.test(attributeText(element, "type") ?? "")) return "typing";
  return ACTION.test(name) ? "action" : "other";
}

// The tag of a native element or of its `motion` version; null for any other component.
function tagOf({ name }: ESTree.JSXOpeningElement): string | null {
  if (name.type === "JSXIdentifier") return /^[a-z]/u.test(name.name) ? name.name : null;
  return name.type === "JSXMemberExpression" && name.object.type === "JSXIdentifier" && /^(?:motion|m)$/u.test(name.object.name) ? name.property.name : null;
}

// A spread or a computed value may make the element a live region.
function isLive(opening: ESTree.JSXOpeningElement): boolean {
  const role = attributeText(opening, "role");
  const live = attributeText(opening, "aria-live");
  return tagOf(opening) === "output" || role === null || LIVE_ROLE.test(role) || live === null || !/^(?:off)?$/u.test(live);
}

function hasText(element: ESTree.JSXElement): boolean {
  return some(element, (part) => part.type === "JSXText" ? /\p{L}/u.test(part.value)
    : part.type === "JSXExpressionContainer" && parentOf(part)?.type !== "JSXAttribute" && staticText(part.expression)?.trim() !== "");
}

// A part of the error may announce it, take the focus or tie it to a field. A dialog takes the focus, and the role `alert` would replace its own.
function hasOtherPart(source: SourceCode, error: ESTree.JSXElement): boolean {
  return some(error, (part) => {
    if (part.type === "JSXAttribute") return part.name.type === "JSXIdentifier" && TIE.test(part.name.name);
    if (part.type !== "JSXOpeningElement") return false;
    const tag = tagOf(part);
    return tag === null ? !part.selfClosing || LIVE_NAME_END.test(source.getText(part.name)) : isLive(part) || (attributeText(part, "role") || tag).includes("dialog");
  });
}

function isInLiveComponent(source: SourceCode, error: ESTree.JSXElement): boolean {
  return (source.getAncestors(error) as Node[]).some((node) => {
    if (node.type !== "JSXElement" || tagOf(node.openingElement) !== null) return false;
    const { name } = node.openingElement;
    const component = name.type === "JSXIdentifier" ? localValue(source, name) : null;
    return LIVE_NAME.test(source.getText(name)) || component !== null && some(component, (part) => part.type === "JSXOpeningElement" && isLive(part));
  });
}

// Another live region shows the state, a component with such a name gets it, or a function that uses it moves the focus or shows a toast.
function isToldElsewhere(source: SourceCode, states: ErrorStates, state: ErrorState, component: FunctionNode): boolean {
  const isTwin = some(component, (part) => part.type === "JSXElement" &&
    (isLive(part.openingElement) || tagOf(part.openingElement) === null && LIVE_NAME.test(source.getText(part.openingElement.name))) &&
    someValue(part, (value) => state.uses.includes(value) || states.behind(value, true) === state));
  return isTwin || state.uses.some((use) => {
    let outer: Node = use;
    for (let fn = enclosingFunction(use); fn !== null && fn !== component; fn = enclosingFunction(fn)) outer = fn;
    return some(outer, (part) => part.type === "CallExpression" && ANNOUNCING_CALL.test(source.getText(part.callee)));
  });
}

function isDrawn(gate: Node): boolean {
  const parent = parentOf(gate);
  return parent !== null && (BRANCH.test(parent.type) ? isDrawn(parent) : parent.type === "JSXExpressionContainer" && parentOf(parent)?.type !== "JSXAttribute");
}

export default defineRule({
  meta: {
    type: "problem",
    docs: { description: "Require an error that appears after an action to be announced.", url: docsUrl(NAME) },
    schema: [],
    messages: {
      silentError:
        "This error appears after an action, but nothing announces it, so a screen reader user does not learn that the action failed. Show it in the project's Alert or FieldError, or put `role=\"alert\"` on this element. If it belongs to one field, tie it to that field with `aria-describedby` and, on submit, move the focus there.",
    },
  },
  createOnce(context) {
    let states: ErrorStates | null = null;

    function check(gate: Gate, view: Node, outcome: boolean): void {
      const source = context.sourceCode;
      const error = unwrapExpression(view);
      const component = enclosingFunction(gate);
      if (states === null || error.type !== "JSXElement" || component === null || CONTROL.test(tagOf(error.openingElement) ?? "a") || !isDrawn(gate)) return;
      const state = states.behind(gate.type === "LogicalExpression" ? gate.left : gate.test, outcome);
      if (state?.owner !== component || !hasText(error) || isHidden(error.openingElement, source) || hasHiddenAncestor(error, source) ||
        hasOtherPart(source, error) || isInLiveComponent(source, error) || isToldElsewhere(source, states, state, component)) return;
      context.report({ node: error.openingElement, messageId: "silentError" });
    }

    return {
      before() {
        if (!/\buse(?:Action)?State\b/u.test(context.sourceCode.text) || !isProductCode(context)) return false;
        states = new ErrorStates(context.sourceCode);
        return true;
      },
      LogicalExpression(node) {
        if (node.operator === "&&") check(node, node.right, true);
      },
      ConditionalExpression(node) {
        if (isEmpty(node.alternate)) check(node, node.consequent, true);
        else if (isEmpty(node.consequent)) check(node, node.alternate, false);
      },
    };
  },
});
