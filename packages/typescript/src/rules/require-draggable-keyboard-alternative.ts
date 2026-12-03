/**
 * @fileoverview require-draggable-keyboard-alternative — drag-only reordering excludes keyboard users.
 *
 * A JSX element with the HTML `draggable` attribute can be moved by pointer only. Its
 * component must also offer a keyboard handler or explicit move up and down controls.
 */

import { defineRule, type ESTree, type Node } from "../types.js";
import { forEachOwnAstChild, parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";

const NAME = "require-draggable-keyboard-alternative";
const KEY_HANDLERS: ReadonlySet<string> = new Set(["onKeyDown", "onKeyUp", "onKeyPress"]);
const MOVE_TEXT = /\bmove\s+(?:\w+\s+){0,3}(?:up|down|earlier|later|left|right)\b|\barrow(?:up|down)\b/iu;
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

function offersKeyboardMove(node: Node): boolean {
  if (node.type === "JSXAttribute") return node.name.type === "JSXIdentifier" && KEY_HANDLERS.has(node.name.name) || forEachOwnAstChild(node, offersKeyboardMove);
  if (node.type === "Identifier") return MOVE_NAME.test(node.name);
  if (node.type === "JSXText") return MOVE_TEXT.test(node.value);
  if (node.type === "Literal") return typeof node.value === "string" && MOVE_TEXT.test(node.value);
  if (node.type === "TemplateElement") return MOVE_TEXT.test(node.value.cooked ?? node.value.raw);
  return forEachOwnAstChild(node, offersKeyboardMove);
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
    docs: { description: "A draggable element needs a keyboard handler or move controls in its component.", url: docsUrl(NAME) },
    schema: [],
    messages: {
      requireDraggableKeyboardAlternative: "This draggable element can only be moved with a pointer. Add a keyboard handler (`onKeyDown`) or explicit move up and down controls in the same component.",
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
        let accessible = verdicts.get(component);
        if (accessible === undefined) {
          accessible = offersKeyboardMove(component);
          verdicts.set(component, accessible);
        }
        if (!accessible) context.report({ node, messageId: "requireDraggableKeyboardAlternative" });
      },
    };
  },
});
