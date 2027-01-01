/**
 * @fileoverview no-dialog-close-while-saving — warn when a dialog's Cancel control stays enabled while the save button next to it shows that it is saving.
 */

import { defineRule, type ESTree, type Identifier, type Node, type SourceCode } from "../types.js";
import { contains, forEachOwnAstChild, isFunction, parentOf, unwrapChain } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { enclosingFunction, localValue } from "../utils/stable-value-binding.js";
import { getPropertyName, leadingText, staticString } from "../utils/static-string.js";

const NAME = "no-dialog-close-while-saving";
const SUMMARY = "Disable a dialog's Cancel button while the dialog saves.";
const DIALOGS: ReadonlySet<string> = new Set(["AlertDialog", "Dialog", "Drawer", "Sheet"]);
const FOOTERS: ReadonlySet<string> = new Set(["AlertDialogFooter", "DialogFooter", "DrawerFooter", "SheetFooter"]);
const CLOSERS: ReadonlySet<string> = new Set(["AlertDialogCancel", "DialogClose", "DrawerClose", "SheetClose"]);
const BUTTONS: ReadonlySet<string> = new Set(["Button", "button"]);
const SAVING_LABEL =
  /^(?:adding|applying|approving|archiving|assigning|canceling|cancelling|changing|confirming|connecting|creating|deleting|deploying|disabling|disconnecting|duplicating|enabling|importing|inviting|leaving|merging|moving|publishing|regenerating|registering|rejecting|removing|renaming|resetting|restoring|revoking|saving|scheduling|sending|starting|submitting|updating|uploading)\b/iu;
const STOPS_THE_SAVE = /^(?!(?:on|set)[A-Z]).*(?:[Aa]bort|[Cc]ancel)/u;
const CLOSES = /close|dismiss|hide|open|show|visible/iu;

export default defineRule({
  meta: {
    type: "problem",
    docs: { description: SUMMARY, url: docsUrl(NAME) },
    schema: [],
    messages: {
      closesWhileSaving:
        "This control can still close the dialog while `{{flag}}` is true. The save goes on, so it can succeed after the user cancelled, and a failure finds the dialog and its input gone. Set `disabled` to `{{flag}}` here and ignore `onOpenChange` while it is true. If closing should stop the save, abort the request in this control's click handler.",
    },
  },
  createOnce(context) {
    return {
      before() {
        const { text } = context.sourceCode;
        if (!text.includes("Footer")) return false;
        const file = { filename: context.filename, cwd: context.cwd };
        return !isTestFile(file) && !isGeneratedFile(file, text);
      },
      JSXElement(footer) {
        if (!FOOTERS.has(elementName(footer))) return;
        const source = context.sourceCode;
        const dialog = enclosingDialog(footer);
        if (dialog === null) return;
        const saves = savingButtons(footer, source);
        const flags = new Set(saves.flatMap((save) => save.flags));
        const [flag] = flags;
        if (flag === undefined || staysOpen(dialog, flags, source)) return;
        for (const control of elementsIn(footer)) {
          if (saves.every(({ button }) => neverShownTogether(control, button))) continue;
          const candidate = { control, dialog, flags, source };
          if (!closesDialog(candidate) || waitsForSave(candidate)) continue;
          context.report({ node: control.openingElement, messageId: "closesWhileSaving", data: { flag } });
        }
      },
    };
  },
});

interface Candidate {
  readonly control: ESTree.JSXElement;
  readonly dialog: ESTree.JSXElement;
  readonly flags: ReadonlySet<string>;
  readonly source: SourceCode;
}

function elementName(element: ESTree.JSXElement): string {
  const { name } = element.openingElement;
  switch (name.type) {
    case "JSXIdentifier":
      return name.name;
    case "JSXMemberExpression":
      return name.property.name;
    case "JSXNamespacedName":
      return "";
  }
}

function elementsIn(root: ESTree.JSXElement): readonly ESTree.JSXElement[] {
  const found: ESTree.JSXElement[] = [];
  const visit = (node: Node): void => {
    if (node.type === "JSXElement") {
      if (DIALOGS.has(elementName(node))) return;
      found.push(node);
    }
    forEachOwnAstChild(node, visit);
  };
  for (const child of root.children) visit(child);
  return found;
}

function enclosingDialog(node: Node): ESTree.JSXElement | null {
  for (let current = parentOf(node); current !== null; current = parentOf(current)) {
    if (current.type === "JSXElement" && DIALOGS.has(elementName(current))) return current;
  }
  return null;
}

function attributes(element: ESTree.JSXElement): readonly ESTree.JSXAttribute[] {
  return element.openingElement.attributes.filter((entry) => entry.type === "JSXAttribute");
}

function attribute(element: ESTree.JSXElement, name: string): ESTree.JSXAttribute | undefined {
  return attributes(element).findLast((entry) => entry.name.type === "JSXIdentifier" && entry.name.name === name);
}

function attributeValue(entry: ESTree.JSXAttribute | undefined): Node | null {
  const value = entry?.value;
  if (value?.type !== "JSXExpressionContainer") return value ?? null;
  return value.expression.type === "JSXEmptyExpression" ? null : unwrapChain(value.expression);
}

interface SavingButton {
  readonly button: ESTree.JSXElement;
  readonly flags: readonly string[];
}

function savingButtons(footer: ESTree.JSXElement, source: SourceCode): readonly SavingButton[] {
  return elementsIn(footer)
    .map((button) => ({ button, flags: [...buttonFlags(button, source), ...localButtonFlags(button, source)] }))
    .filter(({ flags }) => flags.length > 0);
}

function neverShownTogether(control: Node, button: Node): boolean {
  for (let current = parentOf(control); current !== null; current = parentOf(current)) {
    if (current.type !== "ConditionalExpression") continue;
    const { consequent, alternate } = current;
    if (contains(consequent, control) ? contains(alternate, button) : contains(alternate, control) && contains(consequent, button)) return true;
  }
  return false;
}

function buttonFlags(element: ESTree.JSXElement, source: SourceCode): readonly string[] {
  if (!BUTTONS.has(elementName(element))) return [];
  const submits = staticString(attributeValue(attribute(element, "type"))) === "submit";
  if (!submits && attribute(element, "onClick") === undefined) return [];
  const disabledBy = flagsOf(attributeValue(attribute(element, "disabled")), source);
  return disabledBy.filter((flag) => element.children.some((child) => showsSaving(child, flag, source)));
}

function localButtonFlags(element: ESTree.JSXElement, source: SourceCode): readonly string[] {
  const { name } = element.openingElement;
  const component = name.type === "JSXIdentifier" ? localValue(source, name) : null;
  if (component === null || !isFunction(component) || component.body === null) return [];
  const inner = new Set<string>();
  const visit = (node: Node): void => {
    if (node.type === "JSXElement") for (const flag of buttonFlags(node, source)) inner.add(flag);
    forEachOwnAstChild(node, visit);
  };
  visit(component.body);
  return attributes(element).flatMap((entry) =>
    entry.name.type === "JSXIdentifier" && inner.has(entry.name.name) ? flagsOf(attributeValue(entry), source) : [],
  );
}

function flagsOf(node: Node | null, source: SourceCode, seen: Set<Node> = new Set()): readonly string[] {
  if (node === null || seen.has(node)) return [];
  seen.add(node);
  const value = unwrapChain(node);
  switch (value.type) {
    case "LogicalExpression":
      return value.operator === "||" ? [...flagsOf(value.left, source, seen), ...flagsOf(value.right, source, seen)] : [];
    case "BinaryExpression":
      return value.operator === "===" ? [flagText(value, source)] : [];
    case "MemberExpression":
      return [flagText(value, source)];
    case "Identifier":
      return [value.name, ...flagsOf(localValue(source, value), source, seen)];
    default:
      return [];
  }
}

function flagText(node: Node, source: SourceCode): string {
  return source.getText(node).replaceAll("?.", ".");
}

function showsSaving(node: Node, flag: string, source: SourceCode): boolean {
  if (node.type === "ConditionalExpression") {
    const { test, consequent, alternate } = node;
    if (flagsOf(test, source).includes(flag)) return isSavingLabel(consequent);
    if (test.type === "UnaryExpression" && test.operator === "!" && flagsOf(test.argument, source).includes(flag)) return isSavingLabel(alternate);
  }
  if (node.type === "LogicalExpression" && node.operator === "&&" && flagsOf(node.left, source).includes(flag)) {
    return isSavingLabel(node.right);
  }
  if (node.type === "JSXElement") {
    const values = attributes(node).map(attributeValue);
    if (values.some((value) => flagsOf(value, source).includes(flag)) && values.some((value) => value !== null && isSavingLabel(value))) {
      return true;
    }
  }
  return forEachOwnAstChild(node, (child) => showsSaving(child, flag, source));
}

function isSavingLabel(node: Node): boolean {
  const value = unwrapChain(node);
  if (value.type === "JSXText") return SAVING_LABEL.test(value.value.trim());
  const text = staticString(value);
  if (text !== null) return SAVING_LABEL.test(text);
  switch (value.type) {
    case "ConditionalExpression":
      return isSavingLabel(value.consequent) && isSavingLabel(value.alternate);
    case "TemplateLiteral":
      return SAVING_LABEL.test(leadingText(value));
    case "JSXFragment":
      return value.children.some(isSavingLabel);
    case "JSXElement":
      return value.children.some(isSavingLabel) ||
        attributes(value).some((entry) => staticString(attributeValue(entry)) !== null && isSavingLabel(attributeValue(entry) ?? entry));
    case "Identifier": {
      const fallback = parameterDefault(value);
      return fallback !== null && isSavingLabel(fallback);
    }
    default:
      return false;
  }
}

function parameterDefault(identifier: Identifier): Node | null {
  const [parameter] = enclosingFunction(identifier)?.params ?? [];
  if (parameter?.type !== "ObjectPattern") return null;
  for (const property of parameter.properties) {
    if (property.type !== "Property" || property.value.type !== "AssignmentPattern") continue;
    const { left, right } = property.value;
    if (left.type === "Identifier" && left.name === identifier.name) return right;
  }
  return null;
}

function staysOpen(dialog: ESTree.JSXElement, flags: ReadonlySet<string>, source: SourceCode): boolean {
  const open = attributeValue(attribute(dialog, "open"));
  return open !== null && mentions(open, flags, source);
}

function closesDialog({ control, dialog, flags, source }: Candidate): boolean {
  const change = attributeValue(attribute(dialog, "onOpenChange"));
  if (CLOSERS.has(elementName(control))) {
    const hasSpread = dialog.openingElement.attributes.some((entry) => entry.type === "JSXSpreadAttribute");
    if (hasSpread || (change !== null && stopsTheSave(change, source))) return false;
    return !attributes(dialog).some((entry) => {
      const value = attributeValue(entry);
      return value !== null && mentions(value, flags, source);
    });
  }
  const click = attributeValue(attribute(control, "onClick"));
  return BUTTONS.has(elementName(control)) && click !== null && change !== null &&
    closesWithSameCall(click, closeNames(change, source), source);
}

function waitsForSave({ control, dialog, flags, source }: Candidate): boolean {
  if (mentions(control, flags, source) || stopsTheSave(control, source) || mayBeDisabled(control)) return true;
  for (let current = parentOf(control); current !== null && current !== dialog; current = parentOf(current)) {
    // The close control around a button is the one to report.
    if (current.type === "JSXElement" && CLOSERS.has(elementName(current))) return true;
    const condition = blockingCondition(current);
    if (condition !== null && mentions(condition, flags, source)) return true;
  }
  return false;
}

function blockingCondition(ancestor: Node): Node | null {
  switch (ancestor.type) {
    case "ConditionalExpression":
      return ancestor.test;
    case "LogicalExpression":
      return ancestor.left;
    case "JSXElement":
      return attributeValue(attribute(ancestor, "disabled") ?? attribute(ancestor, "inert"));
    default:
      return null;
  }
}

function mayBeDisabled(node: Node): boolean {
  return node.type === "JSXSpreadAttribute" ||
    (node.type === "JSXAttribute" && node.name.type === "JSXIdentifier" && node.name.name === "disabled") ||
    forEachOwnAstChild(node, mayBeDisabled);
}

interface CloseNames {
  readonly handler: string | null;
  readonly called: ReadonlySet<string>;
}

function closeNames(change: Node, source: SourceCode): CloseNames {
  const handler = change.type === "Identifier" ? change.name : null;
  const body = handlerFunction(change, source);
  const called = new Set<string>();
  const forwarded = new Set<string>();
  if (body === null) return { handler, called };
  const [parameter] = body.params;
  const next = parameter?.type === "Identifier" ? parameter.name : null;
  for (const call of callsIn(body)) {
    const name = source.getText(call.callee);
    const [argument] = call.arguments;
    if (argument?.type === "Identifier" && argument.name === next) forwarded.add(name);
    else if (CLOSES.test(name) && closesWith(argument)) called.add(name);
  }
  return { handler, called: forwarded.size > 0 ? forwarded : called };
}

function closesWith(argument: Node | undefined): boolean {
  return argument === undefined || (argument.type === "Literal" && argument.value === false);
}

function closesWithSameCall(click: Node, names: CloseNames, source: SourceCode): boolean {
  const closes = (name: string): boolean => name === names.handler || names.called.has(name);
  return (click.type === "Identifier" && closes(click.name)) || callsClose(click, closes, source, new Set());
}

function callsClose(handler: Node, closes: (name: string) => boolean, source: SourceCode, seen: Set<Node>): boolean {
  const body = handlerFunction(handler, source);
  if (body === null || seen.has(body)) return false;
  seen.add(body);
  return callsIn(body).some((call) =>
    (closesWith(call.arguments[0]) && closes(source.getText(call.callee))) ||
    (call.callee.type === "Identifier" && !closes(call.callee.name) && callsClose(call.callee, closes, source, seen)),
  );
}

function handlerFunction(
  node: Node,
  source: SourceCode,
  seen: Set<Node> = new Set(),
): ESTree.ArrowFunctionExpression | ESTree.Function | null {
  const value = unwrapChain(node);
  if (isFunction(value)) return value;
  if (seen.has(value)) return null;
  seen.add(value);
  if (value.type === "CallExpression") {
    const [callback] = value.arguments;
    return /(?:^|\.)useCallback$/u.test(source.getText(value.callee)) && callback !== undefined ? handlerFunction(callback, source, seen) : null;
  }
  const target = value.type === "Identifier" ? localValue(source, value) : null;
  return target === null ? null : handlerFunction(target, source, seen);
}

function callsIn(root: Node): readonly ESTree.CallExpression[] {
  const calls: ESTree.CallExpression[] = [];
  const visit = (node: Node): void => {
    if (node.type === "CallExpression") calls.push(node);
    if (!isFunction(node)) forEachOwnAstChild(node, visit);
  };
  forEachOwnAstChild(root, visit);
  return calls;
}

function mentions(root: Node, flags: ReadonlySet<string>, source: SourceCode): boolean {
  // A guard may compare the saving state in another way, such as `status !== "saving"`.
  const reads = new Set([...flags].flatMap((flag) => [flag, flag.split(/\s*===/u, 1).join("")]));
  return reaches(root, source, (node) =>
    (node.type === "Identifier" || node.type === "MemberExpression" || node.type === "BinaryExpression") && reads.has(flagText(node, source)));
}

function stopsTheSave(root: Node, source: SourceCode): boolean {
  return reaches(root, source, (node) => {
    const isClick = node.type === "JSXAttribute" && node.name.type === "JSXIdentifier" && node.name.name === "onClick";
    const callee = node.type === "CallExpression" ? unwrapChain(node.callee) : isClick ? attributeValue(node) : node === root ? node : null;
    if (callee?.type === "MemberExpression") return STOPS_THE_SAVE.test(getPropertyName(callee) ?? "");
    return callee?.type === "Identifier" && STOPS_THE_SAVE.test(callee.name) && handlerFunction(callee, source) === null;
  });
}

function reaches(root: Node, source: SourceCode, matches: (node: Node) => boolean): boolean {
  const seen = new Set<Node>();
  const visit = (node: Node): boolean => {
    if (seen.has(node)) return false;
    seen.add(node);
    if (matches(node)) return true;
    if (node.type === "Identifier") {
      const value = localValue(source, node);
      if (value !== null && visit(value)) return true;
    }
    return forEachOwnAstChild(node, visit);
  };
  return visit(root);
}
