/** @fileoverview no-unhandled-clipboard-write — find discarded browser clipboard rejections at JSX click boundaries. */

import { defineRule, type ESTree, type Identifier, type Node, type SourceCode } from "../types.js";
import { unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { COMPONENT_IMPORT_SCHEMA, type ComponentImport, importedComponent, isPassedAsProp } from "../utils/jsx-accessibility.js";
import { isGeneratedFile } from "../utils/paths.js";
import { findVariable } from "../utils/static-string.js";
import { tsrsServices } from "../utils/tsrs-services.js";
import { effectiveAttribute } from "./_web-jsx.js";

const NAME = "no-unhandled-clipboard-write";
const DELEGATION_PROPS: ReadonlySet<string> = new Set(["asChild", "nativeButton", "render"]);
const GLOBAL_NAVIGATOR_RECEIVERS: ReadonlySet<string> = new Set(["window", "globalThis", "self"]);

interface ClipboardWrite {
  readonly call: ESTree.CallExpression;
  readonly clipboard: Identifier;
  readonly method: Identifier;
  readonly continuation: Identifier | undefined;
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
  // Prefer an existing direct-write diagnostic when a handler also contains a chain.
  let firstChain: ClipboardWrite | null = null;
  for (const statement of body.body) {
    if (statement.type === "ThrowStatement") break;
    const returns = statement.type === "ReturnStatement";
    const awaits = statement.type === "ExpressionStatement" && statement.expression.type === "AwaitExpression";
    if (!returns && !awaits) continue;
    const write = clipboardWrite(returns ? statement.argument : statement.expression, source);
    if (write !== null && write.continuation === undefined) return write;
    firstChain ??= write;
    if (returns) break;
  }
  return firstChain;
}

function clipboardWrite(expression: ESTree.Expression | null, source: SourceCode): ClipboardWrite | null {
  const result = expression?.type === "AwaitExpression" ? expression.argument : expression;
  if (result?.type !== "CallExpression" || result.optional) return null;
  let call: Node = result;
  let continuation: Identifier | undefined;
  const chain = result.callee;
  // A success-only then or finally leaves the result able to reject. A spread can supply a rejection handler.
  if (chain.type === "MemberExpression" && !chain.optional && !chain.computed && chain.property.type === "Identifier" &&
    (chain.property.name === "then" || chain.property.name === "finally") &&
    result.arguments.length <= 1 && result.arguments[0]?.type !== "SpreadElement") {
    call = chain.object;
    continuation = chain.property;
  }
  if (call.type !== "CallExpression" || call.optional || call.arguments.length !== 1) return null;
  const method = call.callee;
  if (method.type !== "MemberExpression" || method.optional || method.computed ||
    method.property.type !== "Identifier" || method.property.name !== "writeText") return null;
  const clipboard = method.object;
  if (clipboard.type !== "MemberExpression" || clipboard.optional || clipboard.computed ||
    clipboard.property.type !== "Identifier" || clipboard.property.name !== "clipboard" || !isGlobalNavigator(clipboard.object, source)) return null;
  return { call, clipboard: clipboard.property, method: method.property, continuation };
}

function isGlobalNavigator(node: Node, source: SourceCode): boolean {
  const receiver = unwrapExpression(node);
  if (receiver.type === "Identifier") {
    return receiver.name === "navigator" && (findVariable(source.getScope(receiver), receiver.name)?.defs.length ?? 0) === 0;
  }
  if (
    receiver.type !== "MemberExpression" ||
    receiver.optional ||
    receiver.computed ||
    receiver.property.type !== "Identifier" ||
    receiver.property.name !== "navigator"
  ) {
    return false;
  }
  const root = unwrapExpression(receiver.object);
  return root.type === "Identifier" && GLOBAL_NAVIGATOR_RECEIVERS.has(root.name) &&
    (findVariable(source.getScope(root), root.name)?.defs.length ?? 0) === 0;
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
          const properties: Node[] = candidates.flatMap(({ clipboard, method, continuation }) =>
            continuation === undefined ? [clipboard, method] : [clipboard, method, continuation]
          );
          const symbols = file.symbolsOf(properties);
          let offset = 0;
          return candidates.filter(({ continuation }) => {
            const start = offset;
            offset += continuation === undefined ? 2 : 3;
            return file.isDefaultLibrarySymbol(symbols[start]) && file.isDefaultLibrarySymbol(symbols[start + 1]) &&
              (continuation === undefined || file.isDefaultLibrarySymbol(symbols[start + 2]));
          });
        });
        for (const { call } of proven ?? []) context.report({ node: call, messageId: "noUnhandledClipboardWrite" });
      },
    };
  },
});
