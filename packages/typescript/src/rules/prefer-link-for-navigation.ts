/**
 * @fileoverview prefer-link-for-navigation — a control that only opens another page is a link, not a button.
 *
 * A Base UI `Button` puts `role="button"` on whatever it renders, so a link passed to `render` stops being announced
 * as one. A button whose handler only calls the router has no address: it cannot open in a new tab or be prefetched.
 */

import { defineRule, type ESTree, type Identifier, type Node, type SourceCode } from "../types.js";
import { forEachOwnAstChild, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isStoryFile, isTestFile } from "../utils/paths.js";
import { stableConstInitializer, stableFunctionDeclaration } from "../utils/stable-value-binding.js";
import { scopedStaticString, staticPropertyName } from "../utils/static-string.js";
import { importBinding } from "./_import-binding.js";

const NAME = "prefer-link-for-navigation";
const BUTTON_MODULE = /(?:^|\/)button(?:\.[jt]sx?)?$/iu;
const LINK_NAME = /(?:^|[a-z\d])Link$/u;
/** A link has no counterpart for these, or the element already has another role or target. */
const NOT_A_LINK: ReadonlySet<string> = new Set([
  "aria-expanded", "aria-haspopup", "aria-pressed", "asChild", "disabled", "form", "href", "render", "role", "type",
]);
const EVENT_GUARDS: ReadonlySet<string> = new Set(["preventDefault", "stopPropagation"]);

type FunctionNode = ESTree.Function | ESTree.ArrowFunctionExpression;

export default defineRule({
  meta: {
    type: "problem",
    docs: { description: "A control that only opens another page is a link, not a button.", url: docsUrl(NAME) },
    schema: [],
    messages: {
      linkRenderedByButton:
        "Button gives this link the role of a button, so it is no longer announced as a link. Render the link itself and style it like a button.",
      buttonOnlyNavigates:
        "This button only opens another page. Use a link styled like a button, so it can open in a new tab, be prefetched and be announced as a link.",
    },
  },
  createOnce(context) {
    let source: SourceCode;
    return {
      before() {
        source = context.sourceCode;
        const file = { filename: context.filename, cwd: context.cwd };
        return /<button\b/iu.test(source.text) && !(isTestFile(file) || isStoryFile(file) || isGeneratedFile(file, source.text));
      },
      JSXOpeningElement(node) {
        if (node.name.type !== "JSXIdentifier") return;
        if (node.name.name === "Button" && isButtonImport(node.name, source)) {
          const render = expressionOf(attributeOf(node, "render"));
          if (render !== null && rendersLink(render)) context.report({ node: render, messageId: "linkRenderedByButton" });
        } else if (node.name.name !== "button" && node.name.name !== "Button") return;
        const onClick = expressionOf(attributeOf(node, "onClick"));
        if (onClick === null || !onlyActsOnClick(node)) return;
        const handler = resolveHandler(onClick, source);
        if (handler !== null && onlyNavigates(handler, source)) context.report({ node: onClick, messageId: "buttonOnlyNavigates" });
      },
    };
  },
});

function isButtonImport(name: ESTree.JSXIdentifier, source: SourceCode): boolean {
  const declaration = source.ast.body.find((statement) =>
    statement.type === "ImportDeclaration" && statement.specifiers.some((specifier) => specifier.local.name === name.name));
  return declaration?.type === "ImportDeclaration" && BUTTON_MODULE.test(declaration.source.value);
}

function attributeOf(node: ESTree.JSXOpeningElement, name: string): ESTree.JSXAttribute | undefined {
  return node.attributes
    .filter((attribute) => attribute.type === "JSXAttribute")
    .find((attribute) => attribute.name.type === "JSXIdentifier" && attribute.name.name === name);
}

function expressionOf(attribute: ESTree.JSXAttribute | undefined): Node | null {
  if (attribute?.value?.type !== "JSXExpressionContainer" || attribute.value.expression.type === "JSXEmptyExpression") return null;
  return unwrapExpression(attribute.value.expression);
}

/** A link element with an address, directly or as one side of a condition. */
function rendersLink(node: Node): boolean {
  if (node.type === "ConditionalExpression") return rendersLink(unwrapExpression(node.consequent)) || rendersLink(unwrapExpression(node.alternate));
  if (node.type === "LogicalExpression") return rendersLink(unwrapExpression(node.right));
  if (node.type !== "JSXElement") return false;
  const { attributes, name } = node.openingElement;
  if (name.type !== "JSXIdentifier" || (name.name !== "a" && !LINK_NAME.test(name.name))) return false;
  return attributes.some((attribute) =>
    attribute.type === "JSXAttribute" && attribute.name.type === "JSXIdentifier" && (attribute.name.name === "href" || attribute.name.name === "to"));
}

function onlyActsOnClick(node: ESTree.JSXOpeningElement): boolean {
  return node.attributes.every((attribute) => {
    if (attribute.type !== "JSXAttribute" || attribute.name.type !== "JSXIdentifier") return false;
    const { name } = attribute.name;
    return !NOT_A_LINK.has(name) || (name === "type" && attribute.value?.type === "Literal" && attribute.value.value === "button");
  });
}

function resolveHandler(node: Node, source: SourceCode): FunctionNode | null {
  if (node.type === "Identifier") {
    const value = stableConstInitializer(source, node)?.value;
    return value === undefined ? stableFunctionDeclaration(source, node) : inlineFunction(unwrapExpression(value));
  }
  return inlineFunction(node);
}

function inlineFunction(node: Node): FunctionNode | null {
  return node.type === "ArrowFunctionExpression" || node.type === "FunctionExpression" ? node : null;
}

/** The handler does nothing but one router call; `event.preventDefault()` and `event.stopPropagation()` do not count. */
function onlyNavigates(handler: FunctionNode, source: SourceCode): boolean {
  if (handler.body === null) return false;
  const parameters = new Set(handler.params.map((parameter) => parameter.type === "Identifier" ? parameter.name : ""));
  if (parameters.has("")) return false;
  let action: Node = handler.body;
  if (action.type === "BlockStatement") {
    const statements = action.body.filter((statement) => !isEventGuard(statement, parameters, source));
    const [only] = statements;
    if (statements.length !== 1 || only === undefined) return false;
    if (only.type === "ExpressionStatement") action = only.expression;
    else if (only.type === "ReturnStatement" && only.argument !== null) action = only.argument;
    else return false;
  }
  action = unwrapExpression(action);
  while ((action.type === "UnaryExpression" && action.operator === "void") || action.type === "AwaitExpression") action = unwrapExpression(action.argument);
  return action.type === "CallExpression" && !readsClick(action, parameters) && (isNextPush(action, source) || isTanStackNavigate(action, source));
}

function isEventGuard(statement: Node, parameters: ReadonlySet<string>, source: SourceCode): boolean {
  if (statement.type !== "ExpressionStatement" || statement.expression.type !== "CallExpression") return false;
  const { callee } = statement.expression;
  return callee.type === "MemberExpression" && callee.object.type === "Identifier" && parameters.has(callee.object.name) &&
    EVENT_GUARDS.has(staticPropertyName(callee, source) ?? "");
}

/** The address depends on the click, or is only known after waiting. */
function readsClick(node: Node, parameters: ReadonlySet<string>): boolean {
  if (node.type === "AwaitExpression" || (node.type === "Identifier" && parameters.has(node.name))) return true;
  return forEachOwnAstChild(node, (child) => readsClick(child, parameters));
}

function isNextPush(call: ESTree.CallExpression, source: SourceCode): boolean {
  const { callee } = call;
  if (callee.type !== "MemberExpression" || staticPropertyName(callee, source) !== "push" || callee.object.type !== "Identifier" ||
    hookCall(callee.object, "useRouter", "next/navigation", source) === null) return false;
  const [address] = call.arguments;
  return address !== undefined && address.type !== "SpreadElement" && opensAnotherPage(unwrapExpression(address), source);
}

/** Query-only addresses change a view of this page, which is a button's job. */
function opensAnotherPage(address: Node, source: SourceCode): boolean {
  const text = scopedStaticString(address, source);
  if (text !== null) return text.startsWith("/") && !text.startsWith("/?");
  if (address.type !== "TemplateLiteral") return true;
  const start = address.quasis[0]?.value.cooked ?? "";
  if (start !== "") return start.startsWith("/") && !start.startsWith("/?");
  const [first] = address.expressions;
  return first?.type !== "Identifier" || hookCall(first, "usePathname", "next/navigation", source) === null;
}

function isTanStackNavigate(call: ESTree.CallExpression, source: SourceCode): boolean {
  if (call.callee.type !== "Identifier") return false;
  const hook = hookCall(call.callee, "useNavigate", "@tanstack/react-router", source);
  const [target] = call.arguments;
  if (hook === null || target?.type !== "ObjectExpression") return false;
  const to = staticOption(target, "to", source);
  const [options] = hook.arguments;
  const from = options?.type === "ObjectExpression" ? staticOption(options, "from", source) : null;
  return to !== null && to.startsWith("/") && to !== from && !hasOption(target, "replace");
}

function hookCall(identifier: Identifier, hook: string, module: string, source: SourceCode): ESTree.CallExpression | null {
  const value = stableConstInitializer(source, identifier)?.value;
  if (value?.type !== "CallExpression") return null;
  const binding = importBinding(source, value.callee);
  return binding?.source === module && binding.imported === hook ? value : null;
}

function option(object: ESTree.ObjectExpression, name: string): Node | null {
  for (const property of object.properties) {
    if (property.type === "Property" && !property.computed && property.key.type === "Identifier" && property.key.name === name) return property.value;
  }
  return null;
}

function hasOption(object: ESTree.ObjectExpression, name: string): boolean {
  return option(object, name) !== null || object.properties.some((property) => property.type === "SpreadElement");
}

function staticOption(object: ESTree.ObjectExpression, name: string, source: SourceCode): string | null {
  const value = option(object, name);
  return value === null ? null : scopedStaticString(value, source);
}
