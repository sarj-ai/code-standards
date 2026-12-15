/** @fileoverview no-unhandled-clipboard-write — find discarded browser clipboard rejections at JSX click boundaries. */

import { defineRule, type ESTree, type Identifier, type Node, type SourceCode } from "../types.js";
import { docsUrl } from "../utils/docs-url.js";
import { COMPONENT_IMPORT_SCHEMA, type ComponentImport, importedComponent, isPassedAsProp } from "../utils/jsx-accessibility.js";
import { isGeneratedFile } from "../utils/paths.js";
import { findVariable } from "../utils/static-string.js";
import { tsrsServices } from "../utils/tsrs-services.js";
import { effectiveAttribute } from "./_web-jsx.js";

const NAME = "no-unhandled-clipboard-write";
const DELEGATION_PROPS: ReadonlySet<string> = new Set(["asChild", "nativeButton", "render"]);

interface ClipboardWrite {
  readonly call: ESTree.CallExpression;
  readonly clipboard: Identifier;
  readonly method: Identifier;
}

function ownsClick(opening: ESTree.JSXOpeningElement, components: readonly ComponentImport[], source: SourceCode): boolean {
  if (opening.name.type === "JSXIdentifier" && opening.name.name === "button") return true;
  if (components.length === 0 || opening.attributes.some((attribute) =>
    attribute.type === "JSXSpreadAttribute" ||
    (attribute.name.type === "JSXIdentifier" && DELEGATION_PROPS.has(attribute.name.name))
  )) return false;
  const imported = importedComponent(opening.name, source);
  return imported !== null && components.some(({ module, export: name }) => module === imported.module && name === imported.export);
}

function directWrite(handler: ESTree.ArrowFunctionExpression | ESTree.Function, source: SourceCode): ClipboardWrite | null {
  const body = handler.body;
  if (handler.generator || body === null) return null;
  if (body.type !== "BlockStatement") return clipboardWrite(body, source);
  for (const statement of body.body) {
    if (statement.type === "ReturnStatement") return clipboardWrite(statement.argument, source);
    if (statement.type !== "ExpressionStatement" || statement.expression.type !== "AwaitExpression") continue;
    const write = clipboardWrite(statement.expression, source);
    if (write !== null) return write;
  }
  return null;
}

function clipboardWrite(expression: ESTree.Expression | null, source: SourceCode): ClipboardWrite | null {
  const call = expression?.type === "AwaitExpression" ? expression.argument : expression;
  if (call?.type !== "CallExpression" || call.optional || call.arguments.length !== 1) return null;
  const method = call.callee;
  if (method.type !== "MemberExpression" || method.optional || method.computed ||
    method.property.type !== "Identifier" || method.property.name !== "writeText") return null;
  const clipboard = method.object;
  if (clipboard.type !== "MemberExpression" || clipboard.optional || clipboard.computed ||
    clipboard.property.type !== "Identifier" || clipboard.property.name !== "clipboard") return null;
  const navigator = clipboard.object;
  if (navigator.type !== "Identifier" || navigator.name !== "navigator" ||
    (findVariable(source.getScope(navigator), navigator.name)?.defs.length ?? 0) !== 0) return null;
  return { call, clipboard: clipboard.property, method: method.property };
}

export default defineRule({
  meta: {
    type: "problem",
    docs: {
      description: "Handle browser clipboard rejections in JSX click handlers.",
      url: docsUrl(NAME),
    },
    schema: [{
      type: "object",
      properties: { components: COMPONENT_IMPORT_SCHEMA },
      additionalProperties: false,
    }],
    messages: {
      noUnhandledClipboardWrite:
        "This click handler can discard a rejected clipboard write. Await it inside try/catch or attach a rejection handler, and give the user a way to recover.",
    },
  },
  createOnce(context) {
    let candidates: ClipboardWrite[] = [];
    let components: readonly ComponentImport[] = [];
    return {
      before() {
        const file = { filename: context.filename, cwd: context.cwd };
        const source = context.sourceCode;
        if (isGeneratedFile(file, source.text) || !source.text.includes("writeText")) return false;
        candidates = [];
        const options = context.options[0] as { readonly components?: readonly ComponentImport[] } | undefined;
        components = options?.components ?? [];
        return true;
      },
      JSXElement(node) {
        const opening = node.openingElement;
        const attribute = effectiveAttribute(opening, ["onClick"]);
        if (attribute?.type !== "JSXAttribute" || attribute.value?.type !== "JSXExpressionContainer") return;
        const handler = attribute.value.expression;
        if (handler.type !== "ArrowFunctionExpression" && handler.type !== "FunctionExpression") return;
        const source = context.sourceCode;
        const write = directWrite(handler, source);
        if (write !== null && ownsClick(opening, components, source) && !isPassedAsProp(node, source)) candidates.push(write);
      },
      "Program:exit"() {
        if (candidates.length === 0) return;
        const tsrs = tsrsServices(context);
        const proven = tsrs?.run((file) => {
          const properties: Node[] = candidates.flatMap(({ clipboard, method }) => [clipboard, method]);
          const symbols = file.symbolsOf(properties);
          return candidates.filter((_, index) =>
            file.isDefaultLibrarySymbol(symbols[index * 2]) && file.isDefaultLibrarySymbol(symbols[index * 2 + 1])
          );
        });
        for (const { call } of proven ?? []) context.report({ node: call, messageId: "noUnhandledClipboardWrite" });
      },
    };
  },
});
