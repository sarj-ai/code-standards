/**
 * @fileoverview require-field-accessible-name — a native form field needs a name that a screen reader can announce.
 */

import { defineRule, type ESTree, type Node, type SourceCode } from "../types.js";
import { forEachOwnAstChild, parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import {
  attributeNameStatus, attributeText, childrenNameStatus, hasHiddenAncestor, importedComponent, isHidden, staticText,
} from "../utils/jsx-accessibility.js";
import { fullyStaticClasses, jsxClassName, unconditionalClasses } from "../utils/jsx-class-names.js";
import { getPropertyName, staticString } from "../utils/static-string.js";
import { isGeneratedFile, isStoryFile, isTestFile } from "../utils/paths.js";

const NAME = "require-field-accessible-name";
/** `label` is for a field component that draws its own. */
const NAMING_ATTRIBUTES: readonly string[] = ["aria-label", "aria-labelledby", "title", "label"];
const FIELD = /^(?:input|select|textarea)$/u;
const FIELD_LIKE = /^(?:input|select|textarea)$|(?:Input|Select|Text[Aa]rea|Check[Bb]ox|Switch|Slider|Radio(?:Group)?(?:Item)?|Toggle|Picker|Field|Combobox)$/u;
const TYPE_WITHOUT_LABEL = /^(?:hidden|submit|button|reset|image)$/iu;
const PLAIN_WRAPPER = /^(?:div|span|p)$/u;
const SHOWN_AT_SOME_SIZE = /:(?:block|inline|flex|grid|table|contents)/u;
/** The usual thin wrappers around a native field, which pass every prop on. */
const FIELD_WRAPPER_MODULE = /(?:^|\/)ui\/(?:input|textarea)$/u;
const LABEL_WRAPPER_MODULE = /(?:^|\/)ui\/label$/u;
const LABEL_WRAPPER_EXPORT = /^(?:Label|default)$/u;
const ICON_MODULE = /icon|lucide/iu;
const TICK_BOX = /^(?:Check[Bb]ox|Switch|Toggle|Radio(?:GroupItem)?)$/u;
const FIELD_WRAPPER_EXPORT = /^(?:Input|Textarea|default)$/u;
/** Most files hold no field at all: skip them on their text. */
const FIELD_IN_TEXT = /<(?:input|select|textarea)\b|ui\/(?:input|textarea)["']/u;
/** Components that, going by their name or props, draw a label around their children or hand them an id. */
const LABELLING_COMPONENT = /Label|Field|Control|FormItem/u;
const LABELLING_PROP = /^(?:label|legend|aria-label)$/u;
/** On anything but the closest component, these head a whole section. */
const CLOSE_LABELLING_PROP = /^(?:title|name)$/u;
const LIST_METHOD = /^(?:map|flatMap|from)$/u;

type JsxParent = ESTree.JSXElement | ESTree.JSXFragment;

interface Place {
  readonly parent: JsxParent;
  readonly siblings: readonly Node[];
  readonly index: number;
  readonly repeated: boolean;
}

/** `div` for `<div>` and `<motion.div>`, `FormItem` for `<FormItem>` and `<Form.Item>`. */
function tagName(node: Node | undefined): string {
  if (node?.type !== "JSXElement") return "";
  const { name } = node.openingElement;
  switch (name.type) {
    case "JSXIdentifier":
      return name.name;
    case "JSXMemberExpression":
      return (name.object.type === "JSXIdentifier" && /^[A-Z]/u.test(name.property.name) ? name.object.name : "") + name.property.name;
    case "JSXNamespacedName":
      return "";
  }
}

function hasAttribute(opening: ESTree.JSXOpeningElement, name: string): boolean {
  return opening.attributes.some((entry) => entry.type === "JSXAttribute" && entry.name.name === name);
}

/** The value an attribute is set to, without its braces; null when it is absent or has no value. */
function attributeValue(opening: ESTree.JSXOpeningElement, name: string): Node | null {
  for (const entry of opening.attributes) {
    if (entry.type !== "JSXAttribute" || entry.name.name !== name) continue;
    return entry.value?.type === "JSXExpressionContainer" ? unwrapExpression(entry.value.expression) : entry.value;
  }
  return null;
}

function isImported(name: ESTree.JSXElementName, source: SourceCode, from: RegExp, as: RegExp): boolean {
  const imported = importedComponent(name, source);
  return imported !== null && from.test(imported.module) && as.test(imported.export);
}

function isField({ name }: ESTree.JSXOpeningElement, source: SourceCode): boolean {
  if (name.type !== "JSXIdentifier") return false;
  if (FIELD.test(name.name)) return true;
  return isImported(name, source, FIELD_WRAPPER_MODULE, FIELD_WRAPPER_EXPORT);
}

/** A type such as `hidden` or `submit`, or one that this file does not tell. */
function mayTakeNoLabel(opening: ESTree.JSXOpeningElement): boolean {
  const type = attributeValue(opening, "type");
  if (type === null) return false;
  const texts = (type.type === "ConditionalExpression" ? [type.consequent, type.alternate] : [type]).map(staticText);
  return texts.some((text) => text === null || TYPE_WITHOUT_LABEL.test(text));
}

function isRendered(child: ESTree.JSXChild): boolean {
  if (child.type === "JSXText") return child.value.trim() !== "";
  return child.type !== "JSXExpressionContainer" || child.expression.type !== "JSXEmptyExpression";
}

/** The JSX around a node, through conditions and list callbacks; null where a caller decides what goes around it. */
function placeOf(node: Node): Place | null {
  let child = node;
  let repeated = false;
  for (let parent = parentOf(child); parent !== null; child = parent, parent = parentOf(parent)) {
    if (parent.type === "JSXElement" || parent.type === "JSXFragment") {
      const siblings: readonly Node[] = parent.children.filter(isRendered);
      return { parent, siblings, index: siblings.indexOf(child), repeated };
    }
    if (parent.type === "JSXAttribute" || parent.type === "VariableDeclarator") return null;
    if (parent.type !== "ArrowFunctionExpression" && parent.type !== "FunctionExpression") continue;
    const call = parentOf(parent);
    if (call?.type !== "CallExpression" || call.callee.type !== "MemberExpression" ||
      call.callee.property.type !== "Identifier" || !LIST_METHOD.test(call.callee.property.name)) return null;
    repeated = true;
  }
  return null;
}

function holdsFieldOtherThan(field: Node, node: Node): boolean {
  return forEachOwnAstChild(node, (child) =>
    child !== field && (FIELD_LIKE.test(tagName(child)) || holdsFieldOtherThan(field, child)));
}

/** Whether a label already belongs to something inside it: a field, or a component that may be one. */
function holdsControl(label: Node, source: SourceCode): boolean {
  return forEachOwnAstChild(label, (child) => {
    if (child.type !== "JSXElement") return holdsControl(child, source);
    const { name } = child.openingElement;
    const isOpaque = isComponent(child) && !isHidden(child.openingElement, source) && !isImported(name, source, ICON_MODULE, /./u);
    return isOpaque || FIELD.test(tagName(child)) || holdsControl(child, source);
  });
}

/** The label with content that points at nothing, right before the field or before the wrapper of only this field. */
function unlinkedLabel(field: ESTree.JSXElement, source: SourceCode, isUsedId: (id: string | null) => boolean): ESTree.JSXElement | null {
  let place = placeOf(field);
  while (place !== null && !place.repeated) {
    const { parent, siblings, index } = place;
    const label = siblings[index - 1];
    if (label?.type === "JSXElement" && (tagName(label) === "label" || isImported(label.openingElement.name, source, LABEL_WRAPPER_MODULE, LABEL_WRAPPER_EXPORT))) {
      const opening = label.openingElement;
      // The label after a checkbox or radio button belongs to that one.
      const isUnlinked = !isTickBox(siblings[index - 2]) && attributeText(opening, "htmlFor") === "" && !isUsedId(attributeText(opening, "id")) &&
        !isHidden(opening, source) && childrenNameStatus(label.children, source, []) !== "empty" && !holdsControl(label, source);
      return isUnlinked ? label : null;
    }
    if (parent.type === "JSXElement" && !PLAIN_WRAPPER.test(tagName(parent)) || holdsFieldOtherThan(field, parent)) return null;
    place = placeOf(parent);
  }
  return null;
}

function isTickBox(node: Node | undefined): boolean {
  if (node?.type !== "JSXElement") return false;
  return TICK_BOX.test(tagName(node)) ||
    tagName(node) === "input" && /^(?:checkbox|radio)$/iu.test(attributeText(node.openingElement, "type") ?? "");
}

function hasHidingStyle(node: Node): boolean {
  if (node.type !== "JSXElement") return false;
  const opening = node.openingElement;
  const classes = unconditionalClasses(jsxClassName(opening));
  if (classes.includes("hidden") && !classes.some((name) => SHOWN_AT_SOME_SIZE.test(name))) return true;
  const style = attributeValue(opening, "style");
  return style?.type === "ObjectExpression" && style.properties.some((entry) =>
    entry.type === "Property" && getPropertyName(entry) === "display" && staticString(entry.value) === "none");
}

/** A file input that a button, a label or a drop area may stand in for. */
function isStandInFileInput(opening: ESTree.JSXOpeningElement): boolean {
  if (attributeText(opening, "type")?.toLowerCase() !== "file") return false;
  const classes = fullyStaticClasses(jsxClassName(opening));
  return hasAttribute(opening, "ref") || hasAttribute(opening, "style") ||
    hasAttribute(opening, "className") && classes.length === 0 || classes.includes("sr-only") || classes.includes("opacity-0");
}

/** Whether a component returns the field with at most some icons around it, so that its caller can still name it. */
function isDrawnForCaller(field: ESTree.JSXElement): boolean {
  let place = placeOf(field);
  while (place !== null) {
    const { index, parent, repeated, siblings } = place;
    const isIcon = (sibling: Node): boolean => sibling.type === "JSXElement" && !FIELD_LIKE.test(tagName(sibling)) && !sibling.children.some(isRendered);
    if (repeated || !siblings.every((sibling, at) => at === index || isIcon(sibling))) return false;
    place = placeOf(parent);
  }
  return true;
}

function isComponent(node: Node): boolean {
  return /^[A-Z]/u.test(tagName(node));
}

/** A `<label>` with content around the field, or a component that may draw one or pass an id to its only child. */
function mayBeNamedFromOutside(ancestor: Node, closest: Node | undefined, place: Place | null, source: SourceCode): boolean {
  if (ancestor.type !== "JSXElement") return false;
  const tag = tagName(ancestor);
  const { attributes } = ancestor.openingElement;
  if (tag === "label") return attributeNameStatus(ancestor.openingElement) !== "empty" || childrenNameStatus(ancestor.children, source, []) !== "empty";
  if (!isComponent(ancestor)) return false;
  return LABELLING_COMPONENT.test(tag) || ancestor === place?.parent && place.siblings.length === 1 ||
    attributes.some((entry) => entry.type === "JSXAttribute" && entry.name.type === "JSXIdentifier" && (LABELLING_PROP.test(entry.name.name) || ancestor === closest && CLOSE_LABELLING_PROP.test(entry.name.name)));
}

export default defineRule({
  meta: {
    type: "problem",
    docs: { description: "Require native form fields to have an accessible name.", url: docsUrl(NAME) },
    schema: [],
    messages: {
      unlinkedLabel:
        "Nothing links the <{{label}}> beside this <{{tag}}> to it, so a screen reader does not read the label with the field, and pressing the label does not focus it. Move the <{{tag}}> inside the <{{label}}>. If the layout prevents that, pass the same id, built from useId() at the top of the component, to the field as id and to the label as htmlFor.",
      missingName:
        "A screen reader announces this <{{tag}}> without saying what it is for. Put the field and its visible text inside one <label>. If the layout prevents that, link a <label> with htmlFor and an id built from useId() at the top of the component. Use aria-label only when no text is visible.",
    },
  },
  createOnce(context) {
    let fields: ESTree.JSXElement[] = [];
    let htmlFors: (string | null)[] = [];
    let labelledBys: (string | null)[] = [];

    function isUsedId(id: string | null): boolean {
      return id === null || id !== "" && labelledBys.some((ids) => ids === null || ids.split(/\s+/u).includes(id));
    }

    function check(node: ESTree.JSXElement): void {
      const source = context.sourceCode;
      const opening = node.openingElement;
      const ancestors = source.getAncestors(node) as Node[];
      const closest = ancestors.findLast(isComponent);
      const place = placeOf(node);
      if (attributeNameStatus(opening, NAMING_ATTRIBUTES) !== "empty" || mayTakeNoLabel(opening) || isStandInFileInput(opening) ||
        isHidden(opening, source) || hasHiddenAncestor(node, source) || [node, ...ancestors].some(hasHidingStyle) ||
        ancestors.some((ancestor) => mayBeNamedFromOutside(ancestor, closest, place, source))) return;
      const id = attributeText(opening, "id");
      const label = unlinkedLabel(node, source, isUsedId);
      if (label !== null) {
        if (!isLinked(id)) context.report({ node: opening, messageId: "unlinkedLabel", data: { tag: tagName(node), label: tagName(label) } });
      } else if (id === "" && attributeText(opening, "placeholder")?.trim() === "" && !isDrawnForCaller(node)) {
        context.report({ node: opening, messageId: "missingName", data: { tag: tagName(node) } });
      }
    }

    /** Whether a label can point at this id; a dynamic value may equal any other. */
    function isLinked(id: string | null): boolean {
      return id !== "" && htmlFors.some((htmlFor) => htmlFor === null || id === null || htmlFor === id);
    }

    return {
      before() {
        const file = { filename: context.filename, cwd: context.cwd };
        if (!FIELD_IN_TEXT.test(context.sourceCode.text) || isGeneratedFile(file, context.sourceCode.text) || isTestFile(file) || isStoryFile(file)) return false;
        fields = [];
        htmlFors = [];
        labelledBys = [];
        return true;
      },
      JSXElement(node) {
        const opening = node.openingElement;
        if (hasAttribute(opening, "htmlFor")) htmlFors.push(attributeText(opening, "htmlFor"));
        if (hasAttribute(opening, "aria-labelledby")) labelledBys.push(attributeText(opening, "aria-labelledby"));
        if (isField(opening, context.sourceCode)) fields.push(node);
      },
      "Program:exit"() {
        fields.forEach(check);
      },
    };
  },
});
