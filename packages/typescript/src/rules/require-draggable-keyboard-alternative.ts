/**
 * @fileoverview require-draggable-keyboard-alternative — drag-only reordering excludes keyboard users.
 *
 * A JSX element with the HTML `draggable` attribute can be moved by pointer only. Its
 * element or its row must also carry a keyboard handler, or the component must offer explicit move up and down controls.
 */

import { defineRule, type ESTree, type Node } from "../types.js";
import { forEachOwnAstChild, parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";

const NAME = "require-draggable-keyboard-alternative";
const KEY_HANDLERS: ReadonlySet<string> = new Set(["onKeyDown", "onKeyUp", "onKeyPress"]);
const MOVE_TEXT = /\bmove\s+(?:\w+\s+){0,3}(?:up|down|earlier|later|left|right)\b|\barrow(?:up|down)\b/iu;
const KEYBOARD_SPREAD = /key|keyboard/iu;
const MOVE_NAME = /[Mm]ove(?:Up|Down|Earlier|Later|Left|Right)|^(?:on)?(?:up|down)$/u;

type FunctionNode = ESTree.Function | ESTree.ArrowFunctionExpression;

/** The nearest capitalized function around a node, else the outermost function, else the module. */
function owningComponent(node: Node): Node {
  let outermost: Node | null = null;
  for (let ancestor = parentOf(node); ancestor !== null; ancestor = parentOf(ancestor)) {
    const fn = asFunction(ancestor);
    if (fn === null) continue;
    outermost = fn;
    if (/^[A-Z]/u.test(functionName(fn) ?? "")) return fn;
  }
  return outermost ?? ancestorProgram(node);
}

function asFunction(node: Node): FunctionNode | null {
  return node.type === "FunctionDeclaration" || node.type === "FunctionExpression" || node.type === "ArrowFunctionExpression" ? node : null;
}

function functionName(node: FunctionNode): string | null {
  if (node.type !== "ArrowFunctionExpression" && node.id !== null) return node.id.name;
  let parent = parentOf(node);
  while (parent !== null && (parent.type === "CallExpression" || parent.type === "TSAsExpression" || parent.type === "TSSatisfiesExpression")) parent = parentOf(parent);
  return parent?.type === "VariableDeclarator" && parent.id.type === "Identifier" ? parent.id.name : null;
}

function ancestorProgram(node: Node): Node {
  let current = node;
  for (let parent = parentOf(current); parent !== null; parent = parentOf(parent)) current = parent;
  return current;
}

/** Explicit move controls: text, labels or handler names that say a row can move up, down or along. */
function offersMoveControls(node: Node): boolean {
  if (node.type === "Identifier") return MOVE_NAME.test(node.name);
  if (node.type === "JSXText") return MOVE_TEXT.test(node.value);
  if (node.type === "Literal") return typeof node.value === "string" && MOVE_TEXT.test(node.value);
  if (node.type === "TemplateElement") return MOVE_TEXT.test(node.value.cooked ?? node.value.raw);
  return forEachOwnAstChild(node, offersMoveControls);
}

/** The draggable element and its row (the nearest enclosing JSX element) must carry the handler. */
function keyboardOnElementOrRow(attribute: ESTree.JSXAttribute, text: (node: Node) => string): boolean {
  const opening = parentOf(attribute);
  if (opening?.type !== "JSXOpeningElement") return false;
  if (hasKeyboardProps(opening, text)) return true;
  const row = parentOf(parentOf(opening) ?? opening);
  return row?.type === "JSXElement" && hasKeyboardProps(row.openingElement, text);
}

/** A key handler, or a spread of keyboard props, on the opening element. */
function hasKeyboardProps(opening: ESTree.JSXOpeningElement, text: (node: Node) => string): boolean {
  return opening.attributes.some((attribute) =>
    attribute.type === "JSXSpreadAttribute"
      ? KEYBOARD_SPREAD.test(text(attribute.argument))
      : attribute.name.type === "JSXIdentifier" && KEY_HANDLERS.has(attribute.name.name));
}

function isDraggableOn(attribute: ESTree.JSXAttribute): boolean {
  if (attribute.name.type !== "JSXIdentifier" || attribute.name.name !== "draggable") return false;
  const value = attribute.value;
  if (value === null) return true;
  if (value.type === "Literal") return value.value !== "false";
  if (value.type !== "JSXExpressionContainer" || value.expression.type === "JSXEmptyExpression") return true;
  const expression = unwrapExpression(value.expression);
  return !(expression.type === "Literal" && (expression.value === false || expression.value === "false"));
}

export default defineRule({
  meta: {
    type: "problem",
    docs: { description: "A draggable element needs a keyboard handler on it or its row, or move controls in its component.", url: docsUrl(NAME) },
    schema: [],
    messages: {
      requireDraggableKeyboardAlternative: "This draggable element can only be moved with a pointer. Add a keyboard handler (`onKeyDown`) on this element or its row, or explicit move up and down controls in the same component.",
    },
  },
  createOnce(context) {
    let verdicts = new WeakMap<Node, boolean>();

    return {
      before() {
        verdicts = new WeakMap();
        const file = { filename: context.filename, cwd: context.cwd };
        return !(isTestFile(file) || isGeneratedFile(file, context.sourceCode.text));
      },
      JSXAttribute(node: ESTree.JSXAttribute) {
        if (!isDraggableOn(node)) return;
        const component = owningComponent(node);
        let controls = verdicts.get(component);
        if (controls === undefined) {
          controls = offersMoveControls(component);
          verdicts.set(component, controls);
        }
        if (!controls && !keyboardOnElementOrRow(node, (child) => context.sourceCode.getText(child))) context.report({ node, messageId: "requireDraggableKeyboardAlternative" });
      },
    };
  },
});
